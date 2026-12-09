import { api } from './api.js';
import { _buildChatBubbleToolbarHtml } from './chat-compose.js';
import { formatChatContent, openRepoFileFromChat } from './chat-files.js';
import { switchChatSession } from './chat-sessions.js';
import { createRenderActions } from './dom/list-controls.js';
import { escHtml, escapeHtml } from './dom/text.js';
import { switchTab } from './navigation.js';
import { adsShell } from './shell.js';
import { externalSessionsState, projectState } from './state.js';
import { formatTime } from './workspace-files.js';

// ==================== 外部会话浏览器（Cursor） ====================
// 入口：侧栏 📜 外部会话 → switchTab('external-sessions') → adsShell.openMain({type:'external-sessions'})
//      → _loadMainTabContent → _mountExternalSessionsPane
// DOM 策略（2026-10-10 改）：切 Tab 不再销毁重建 —— 搬走缓存在内存里，切回时原样放回，
// 不重新拉列表/详情；只有点 ↻ 刷新按钮或关掉 Tab 重开才重新读数据。
// 气泡：直接复用 .chat-msg / .chat-msg-content / .chat-msg-bubble + formatChatContent。

// —— 面板 DOM 缓存：_loadMainTabContent 切到别的 Tab 前 _esEvictPane() 把整棵面板搬进来，
//    切回外部会话 Tab 时直接放回 host，跳过 _mountExternalSessionsPane 的异步拉取 ——
         // 缓存的 .external-sessions-pane 根节点
      // 缓存对应的 projectId（切项目后缓存失效，重新拉）
     // 搬走时左侧列表滚动位置（切回时恢复）
   // 搬走时右栏滚动位置（切回时恢复）


let _esSearchTimer = null;
let _esSearchSeq = 0;
let _esHitIndex = -1;   // 当前会话里高亮命中的下标，-1 表示还没有

// —— 右栏滚动位置记忆：首次打开会话滚到底（最新消息），打开过则恢复上次滚动位置 ——
// scrollTop 按 sessionId 存 localStorage，面板关掉再开也保留。
let _esSuppressScroll = false;          // 渲染/恢复滚动期间，scroll 事件不算用户滚动，不落盘
const _ES_SCROLL_PREFIX = 'esScrollPos:';
let _esScrollSaveQueued = false;        // rAF 节流：滚动事件每帧只写一次 localStorage
let _esScrollPending = null;            // 待保存的 { sid, top }（滚动停止时落到最后一帧的位置）

function _esSaveScrollPos(sessionId, scrollTop) {
    if (!sessionId) return;
    try { localStorage.setItem(_ES_SCROLL_PREFIX + sessionId, String(Math.round(scrollTop))); } catch {}
}
function _esGetScrollPos(sessionId) {
    try {
        const v = localStorage.getItem(_ES_SCROLL_PREFIX + sessionId);
        return v === null ? null : parseInt(v, 10);
    } catch { return null; }
}
function _esOnScroll(e) {
    if (_esSuppressScroll) return;
    _esScrollPending = { sid: externalSessionsState.esState.activeSessionId, top: e.currentTarget.scrollTop };
    if (_esScrollSaveQueued) return;
    _esScrollSaveQueued = true;
    requestAnimationFrame(() => {
        _esScrollSaveQueued = false;
        if (_esScrollPending) {
            _esSaveScrollPos(_esScrollPending.sid, _esScrollPending.top);
            _esScrollPending = null;
        }
    });
}

/** 把当前外部会话面板整棵 DOM 搬到内存缓存（切到别的 Tab 前调用），
 *  避免 _loadMainTabContent 的 host.innerHTML 重建把它连根销毁、切回时重读数据。
 *  顺带记下左右两栏滚动位置 —— 搬 DOM 后浏览器可能把 scrollTop 归零，切回时要显式恢复。 */
function _esEvictPane() {
    const pane = document.querySelector('.external-sessions-pane');
    if (pane) {
        const listEl = document.getElementById('esPanelList');
        const outEl = document.getElementById('esPanelOutput');
        externalSessionsState.esListScrollTop = listEl ? listEl.scrollTop : 0;
        externalSessionsState.esOutputScrollTop = outEl ? outEl.scrollTop : 0;
        externalSessionsState.esPaneEl = pane;
        externalSessionsState.esPaneProject = externalSessionsState.esState.projectId || '';
        pane.remove();
    }
}

/** 入口：由 adsShell._loadMainTabContent 调用，重建整块 DOM 并异步拉数据 */
async function _mountExternalSessionsPane(tab, host) {
    const controls = createRenderActions();
    const projectId = tab.projectId || projectState.currentProjectId || '';
    const showThinking = _esReadShowThinkingPref();
    // 切 Tab 会销毁重建面板 DOM；选中的会话和搜索框也从 localStorage 恢复，
    // 用户从别的 Tab 回来时不用重新找会话（滚动位置本来就有记忆）。
    const savedSid = _esReadActiveSession(projectId);
    const savedQuery = _esReadSearchQuery(projectId);
    const provider = _esReadProviderPref(projectId);
    externalSessionsState.esState = {
        projectId,
        provider,
        sessions: [],
        allSessions: [],
        filtered: [],
        activeSessionId: savedSid,
        searchQuery: savedQuery,
        serverSearched: false,
        searching: false,
        rootsResolved: null,
        providerAvailable: true,
        showThinking,
    };

    // 复用 tasksSidePanel 的双栏骨架，id 换 es 前缀；外壳 class 用 external-sessions-pane，便于 CSS 定位
    // es-hide-thinking 根据开关初始状态挂上；CSS 整条隐藏 thinking 气泡
    const hideCls = showThinking ? '' : ' es-hide-thinking';
    const _provOpt = (v, label) => `<button class="es-prov-btn${provider === v ? ' active' : ''}" data-prov="${v}" ${controls.click(() => _esSwitchProvider(v))}>${label}</button>`;
    const pane = document.createElement('div');
    pane.className = 'external-sessions-pane' + hideCls;
    pane.style.cssText = 'display:flex;flex-direction:column;height:100%;overflow:hidden;';
    controls.mount(pane, `
            <div style="display:flex;align-items:center;justify-content:space-between;
                        padding:8px 12px;border-bottom:1px solid var(--border);flex-shrink:0;">
                <span style="font-size:12px;font-weight:600;">📜 外部会话</span>
                <div class="es-prov-switch" style="display:flex;align-items:center;gap:10px;">
                    <div style="display:flex;border:1px solid var(--border);border-radius:4px;overflow:hidden;">
                        ${_provOpt('cursor', 'Cursor')}${_provOpt('codebuddy', 'CodeBuddy')}${_provOpt('claude', 'Claude')}
                    </div>
                    <button class="btn btn-sm" ${controls.click(() => _esImportToChat())}
                        title="把当前选中的外部会话（文字 + 图片）导入为 ADS 聊天会话">⬇ 导入到 AI 助手</button>
                    <label class="es-toggle-thinking" title="默认隐藏模型思考过程，和 Cursor 原生体验一致">
                        <input type="checkbox" ${showThinking ? 'checked' : ''}
                            ${controls.change((_event, node) => _esSetShowThinking(node.checked))}>
                        <span>显示思考</span>
                    </label>
                    <button class="btn-icon" ${controls.click(() => _esRefresh())} title="刷新" style="font-size:12px;">↻</button>
                </div>
            </div>
            <div class="es-search-bar">
                <input id="esSearchInput" type="text" value="${escapeHtml(savedQuery)}"
                    placeholder="🔍 搜索标题或对话内容…">
                <div id="esSearchNav" class="es-search-nav" hidden>
                    <span id="esSearchCount"></span>
                    <button type="button" class="es-search-nav-btn" ${controls.click(() => _esSearchNav(-1))} title="上一处（Shift+Enter）">↑</button>
                    <button type="button" class="es-search-nav-btn" ${controls.click(() => _esSearchNav(1))} title="下一处（Enter）">↓</button>
                </div>
            </div>
            <div style="display:flex;flex:1;overflow:hidden;min-height:0;">
                <div id="esPanelList" style="width:260px;flex-shrink:0;overflow-y:auto;font-size:11px;">
                    <div style="padding:12px;color:var(--text-muted);">加载中…</div>
                </div>
                <div id="esPanelResizer" style="width:4px;flex-shrink:0;cursor:col-resize;
                     background:transparent;border-right:1px solid var(--border);transition:background .15s;"
                     title="拖拽调整宽度"></div>
                <div id="esPanelOutput" style="flex:1;overflow:auto;padding:12px;">
                    <div style="color:var(--text-muted);padding-top:30px;text-align:center;font-size:12px;">
                        ← 选择左侧会话查看完整气泡
                    </div>
                </div>
            </div>`);
    host.replaceChildren(pane);
    const search = pane.querySelector('#esSearchInput');
    search.addEventListener('input', () => _esSearch(search.value));
    search.addEventListener('keydown', _esSearchKeydown);
    pane.querySelector('#esPanelResizer').addEventListener('mousedown', _esPanelResizeStart);
    pane.querySelector('#esPanelOutput').addEventListener('scroll', _esOnScroll);


    _esRestoreListWidth();
    await _esRefresh();
}

/** 读/写"显示思考"开关的 localStorage 偏好 */
function _esReadShowThinkingPref() {
    try { return localStorage.getItem('esShowThinking') === '1'; } catch { return false; }
}
function _esSetShowThinking(checked) {
    externalSessionsState.esState.showThinking = !!checked;
    try { localStorage.setItem('esShowThinking', checked ? '1' : '0'); } catch {}
    const pane = document.querySelector('.external-sessions-pane');
    if (pane) pane.classList.toggle('es-hide-thinking', !checked);
    // 思考块显隐会改变可见命中，重标一次，计数和上一个/下一个才跟得上
    _esHighlightOpenSession();
}

function _esResetOutputPlaceholder() {
    const outEl = document.getElementById('esPanelOutput');
    if (!outEl) return;
    outEl.innerHTML = `
        <div style="color:var(--text-muted);padding-top:30px;text-align:center;font-size:12px;">
            ← 选择左侧会话查看完整气泡
        </div>`;
}

// —— provider 切换（cursor / codebuddy），按项目存 localStorage ——
function _esReadProviderPref(projectId) {
    try { return localStorage.getItem('esProvider:' + projectId) || 'cursor'; } catch { return 'cursor'; }
}
function _esSwitchProvider(provider) {
    if (!externalSessionsState.esState || externalSessionsState.esState.provider === provider) return;
    externalSessionsState.esState.provider = provider;
    try { localStorage.setItem('esProvider:' + externalSessionsState.esState.projectId, provider); } catch {}
    // 作废上一个 provider 的搜索/列表请求，换 provider 后旧选中的会话 id 不通用，清掉重新选并清空右栏残留内容
    _esSearchSeq++;
    clearTimeout(_esSearchTimer);
    externalSessionsState.esState.activeSessionId = '';
    _esSaveActiveSession(externalSessionsState.esState.projectId, '');
    _esResetOutputPlaceholder();
    // 高亮切到新 provider
    const pane = document.querySelector('.external-sessions-pane');
    if (pane) {
        pane.querySelectorAll('.es-prov-btn').forEach(b => b.classList.toggle('active', b.dataset.prov === provider));
    }
    _esRefresh();
}

// —— 选中会话 / 搜索关键字持久化：按项目存 localStorage，键值对齐 esScrollPos 的做法 ——
// 切 Tab 重建面板后据此自动恢复；会话被删（列表里找不到）时清掉记录，避免悬空高亮。
function _esReadActiveSession(projectId) {
    try { return localStorage.getItem('esActiveSession:' + projectId) || ''; } catch { return ''; }
}
function _esSaveActiveSession(projectId, sessionId) {
    try {
        if (sessionId) localStorage.setItem('esActiveSession:' + projectId, sessionId);
        else localStorage.removeItem('esActiveSession:' + projectId);
    } catch {}
}
function _esReadSearchQuery(projectId) {
    try { return localStorage.getItem('esSearchQuery:' + projectId) || ''; } catch { return ''; }
}
function _esSaveSearchQuery(projectId, q) {
    try {
        if (q) localStorage.setItem('esSearchQuery:' + projectId, q);
        else localStorage.removeItem('esSearchQuery:' + projectId);
    } catch {}
}

/** 拉会话列表。_esState 填入 sessions / rootsResolved / providerAvailable，然后 _esRenderList */
async function _esRefresh() {
    const pid = externalSessionsState.esState.projectId;
    const prov = externalSessionsState.esState.provider;
    const listEl = document.getElementById('esPanelList');
    if (!pid) {
        if (listEl) listEl.innerHTML = `<div style="padding:12px;color:var(--text-muted);">未选择项目</div>`;
        return;
    }
    if (listEl) listEl.innerHTML = `<div style="padding:12px;color:var(--text-muted);">加载中…</div>`;
    try {
        const data = await api(`/projects/${encodeURIComponent(pid)}/external-sessions?provider=${encodeURIComponent(prov)}`);
        if (externalSessionsState.esState.projectId !== pid || externalSessionsState.esState.provider !== prov) return;
        externalSessionsState.esState.sessions = Array.isArray(data.sessions) ? data.sessions : [];
        externalSessionsState.esState.allSessions = externalSessionsState.esState.sessions.slice();
        externalSessionsState.esState.filtered = externalSessionsState.esState.sessions.slice();
        externalSessionsState.esState.serverSearched = false;
        externalSessionsState.esState.searching = false;
        externalSessionsState.esState.rootsResolved = Array.isArray(data.roots) ? data.roots : [];
        externalSessionsState.esState.providerAvailable = data.provider_available !== false;
        _esRenderList();
        const pendingQ = (externalSessionsState.esState.searchQuery || '').trim();
        if (pendingQ.length >= 2) {
            const seq = ++_esSearchSeq;
            externalSessionsState.esState.searching = true;
            _esRenderList();
            _esContentSearch(pendingQ, seq);
        }
        // 恢复上次选中的会话：还在列表里就自动打开右栏；已被删或还没选则默认打开第一条
        if (externalSessionsState.esState.activeSessionId) {
            if (externalSessionsState.esState.sessions.some(s => s.id === externalSessionsState.esState.activeSessionId)) {
                _esSelectSession(externalSessionsState.esState.activeSessionId);
                return;
            }
            externalSessionsState.esState.activeSessionId = '';
            _esSaveActiveSession(pid, '');
        }
        if (externalSessionsState.esState.filtered.length > 0) {
            _esSelectSession(externalSessionsState.esState.filtered[0].id);
        } else {
            _esResetOutputPlaceholder();
        }
    } catch (e) {
        console.error('[external-sessions] list failed', e);
        if (listEl) listEl.innerHTML = `
            <div style="padding:12px;color:var(--danger);">加载失败：${escHtml(String(e.message || e))}</div>`;
    }
}

/** 过滤 + 填 list 栏 */
function _esRenderList() {
    const listEl = document.getElementById('esPanelList');
    if (!listEl) return;
    try { _esRenderListBody(listEl); }
    finally { _esUpdateSearchChrome(); }
}

function _esRenderListBody(listEl) {
    const controls = createRenderActions();

    // 空态分三种，提示信息要能区分
    if (!externalSessionsState.esState.providerAvailable) {
        listEl.innerHTML = `
            <div style="padding:16px 12px;color:var(--text-muted);font-size:12px;line-height:1.6;">
                <div style="font-weight:600;margin-bottom:6px;">没找到 Cursor 用户目录</div>
                默认位置是 <code>%APPDATA%\\Cursor\\User</code>，可以设环境变量 <code>CURSOR_USER_DIR</code> 覆盖。
            </div>`;
        return;
    }
    if (!externalSessionsState.esState.rootsResolved || externalSessionsState.esState.rootsResolved.length === 0) {
        controls.mount(listEl, `
            <div style="padding:16px 12px;color:var(--text-muted);font-size:12px;line-height:1.6;">
                <div style="font-weight:600;margin-bottom:6px;">项目没设仓库路径</div>
                去「设置 → 仓库配置」填一下 git 仓库路径或 extra_paths，才知道去哪里匹配 Cursor workspace。
                <div style="margin-top:10px;">
                    <button class="btn btn-sm" ${controls.click(() => switchTab('settings-repo'))}>去设置</button>
                </div>
            </div>`);
        return;
    }

    const q = (externalSessionsState.esState.searchQuery || '').trim();
    const ql = q.toLowerCase();
    if (externalSessionsState.esState.serverSearched && q.length >= 2) {
        externalSessionsState.esState.filtered = externalSessionsState.esState.sessions.slice();
    } else {
        const source = (externalSessionsState.esState.allSessions && externalSessionsState.esState.allSessions.length)
            ? externalSessionsState.esState.allSessions
            : externalSessionsState.esState.sessions;
        externalSessionsState.esState.filtered = ql
            ? source.filter(s => {
                const hay = ((s.title || '') + ' ' + ((s.extra && s.extra.subtitle) || '')).toLowerCase();
                return hay.includes(ql);
            })
            : source.slice();
    }

    if (externalSessionsState.esState.filtered.length === 0) {
        const msg = externalSessionsState.esState.searching
            ? '正在搜索对话内容…'
            : (q ? '没有会话的标题或内容包含这段文字' : '没有命中任何会话');
        listEl.innerHTML = `
            <div style="padding:16px 12px;color:var(--text-muted);font-size:12px;">${msg}</div>`;
        return;
    }

    const statusHtml = externalSessionsState.esState.searching
        ? `<div class="es-search-status">正在搜索对话内容…</div>` : '';
    controls.mount(listEl, statusHtml + externalSessionsState.esState.filtered.map(s => {
        const activeCls = s.id === externalSessionsState.esState.activeSessionId ? ' active' : '';
        const updatedShort = (s.updated_at || '').slice(0, 10);
        const subtitle = (s.extra && s.extra.subtitle) || '';
        const snippet = (s.extra && s.extra.match_snippet) || '';
        const archivedBadge = s.is_archived
            ? '<span style="color:var(--text-muted);font-size:10px;">📦</span> '
            : '';
        return `
            <div class="tasks-panel-item${activeCls}" data-session-id="${escapeHtml(s.id)}"
                 ${controls.click(() => _esSelectSession(s.id))}
                 style="padding:8px 10px;cursor:pointer;border-bottom:1px solid var(--border);">
                <div style="font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
                    ${archivedBadge}${_esHighlightHtml(s.title || '(未命名)', q)}
                </div>
                ${subtitle ? `<div style="color:var(--text-muted);font-size:10px;margin-top:2px;
                     white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escHtml(subtitle)}</div>` : ''}
                ${snippet ? `<div class="es-match-snippet">${_esHighlightHtml(snippet, q)}</div>` : ''}
                <div style="color:var(--text-muted);font-size:10px;margin-top:2px;">${updatedShort}</div>
            </div>`;
    }).join(''));
}

/** 搜索框 oninput。先按标题过滤，满 2 个字再向服务端查对话正文。 */
function _esSearch(val) {
    externalSessionsState.esState.searchQuery = (val || '').trim();
    _esSaveSearchQuery(externalSessionsState.esState.projectId, externalSessionsState.esState.searchQuery);
    externalSessionsState.esState.serverSearched = false;
    clearTimeout(_esSearchTimer);
    const q = externalSessionsState.esState.searchQuery;
    if (!q) {
        _esSearchSeq++;
        externalSessionsState.esState.searching = false;
        if (externalSessionsState.esState.allSessions && externalSessionsState.esState.allSessions.length) {
            externalSessionsState.esState.sessions = externalSessionsState.esState.allSessions.slice();
        }
        _esRenderList();
        _esHighlightOpenSession();
        return;
    }
    externalSessionsState.esState.searching = q.length >= 2;
    _esRenderList();
    _esHighlightOpenSession();
    if (q.length < 2) return;
    const seq = ++_esSearchSeq;
    _esSearchTimer = setTimeout(() => _esContentSearch(q, seq), 280);
}

async function _esContentSearch(q, seq) {
    const pid = externalSessionsState.esState.projectId;
    if (!pid) return;
    try {
        const data = await api(
            `/projects/${encodeURIComponent(pid)}/external-sessions?provider=${encodeURIComponent(externalSessionsState.esState.provider)}&q=${encodeURIComponent(q)}`
        );
        if (seq !== _esSearchSeq || (externalSessionsState.esState.searchQuery || '') !== q) return;
        externalSessionsState.esState.sessions = Array.isArray(data.sessions) ? data.sessions : [];
        externalSessionsState.esState.serverSearched = true;
    } catch (e) {
        if (seq !== _esSearchSeq) return;
        console.error('[external-sessions] content search failed', e);
    } finally {
        if (seq === _esSearchSeq) {
            externalSessionsState.esState.searching = false;
            _esRenderList();
            _esHighlightOpenSession({ scroll: true });
        }
    }
}

/** 把关键字包成 <mark>。text 先转义，避免把会话正文当 HTML。 */
function _esHighlightHtml(text, q) {
    const raw = String(text || '');
    const query = (q || '').trim();
    if (!query) return escHtml(raw);
    const lower = raw.toLowerCase();
    const ql = query.toLowerCase();
    let html = '';
    let i = 0;
    while (i < raw.length) {
        const at = lower.indexOf(ql, i);
        if (at < 0) {
            html += escHtml(raw.slice(i));
            break;
        }
        html += escHtml(raw.slice(i, at));
        html += `<mark class="es-search-hit">${escHtml(raw.slice(at, at + query.length))}</mark>`;
        i = at + query.length;
    }
    return html;
}

/** 右栏正文里的命中（不含左侧列表标题上的 mark）。 */
function _esSearchHits() {
    const out = document.getElementById('esPanelOutput');
    if (!out) return [];
    const root = out.querySelector('.chat-messages');
    if (!root) return [];
    return [...root.querySelectorAll('mark.es-search-hit')];
}

/** 搜索框右侧：会话个数 + 当前会话第几处/共几处。没有关键字时整块隐藏。 */
function _esUpdateSearchChrome() {
    const nav = document.getElementById('esSearchNav');
    const countEl = document.getElementById('esSearchCount');
    if (!nav || !countEl) return;
    const q = (externalSessionsState.esState.searchQuery || '').trim();
    nav.hidden = !q;
    if (!q) return;
    const sessions = (externalSessionsState.esState.filtered || []).length;
    const hits = _esSearchHits();
    const n = hits.length;
    const sessionText = `${sessions} 个会话`;
    let hitText;
    if (externalSessionsState.esState.searching && !n) hitText = '搜索中…';
    else if (!n) hitText = '本页 0 处';
    else hitText = `${(_esHitIndex >= 0 ? _esHitIndex + 1 : 1)}/${n}`;
    countEl.textContent = `${sessionText} · ${hitText}`;
    nav.querySelectorAll('.es-search-nav-btn').forEach(btn => {
        btn.disabled = n === 0;
    });
}

function _esSearchKeydown(event) {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    _esSearchNav(event.shiftKey ? -1 : 1);
}

/** 在当前会话的命中之间跳。delta 为 1 下一处，-1 上一处，到头后绕回。 */
function _esSearchNav(delta) {
    const hits = _esSearchHits();
    if (!hits.length) return;
    const base = _esHitIndex < 0 ? -1 : _esHitIndex;
    _esActivateHit(base + delta, true);
}

function _esActivateHit(index, scroll) {
    const hits = _esSearchHits();
    if (!hits.length) {
        _esHitIndex = -1;
        _esUpdateSearchChrome();
        return;
    }
    const len = hits.length;
    _esHitIndex = ((index % len) + len) % len;
    hits.forEach((m, i) => m.classList.toggle('es-search-hit-current', i === _esHitIndex));
    if (scroll) {
        const mark = hits[_esHitIndex];
        _esRevealHit(mark);
        _esSuppressScroll = true;
        mark.scrollIntoView({ block: 'center', inline: 'nearest' });
        _esSuppressScroll = false;
    }
    _esUpdateSearchChrome();
}

/** 右栏已打开的会话里标出关键字。scroll 为真时滚到第一处，并展开包住它的折叠条。 */
function _esHighlightOpenSession(opts) {
    const out = document.getElementById('esPanelOutput');
    if (!out) {
        _esUpdateSearchChrome();
        return;
    }
    out.querySelectorAll('mark.es-search-hit').forEach(m => {
        m.replaceWith(document.createTextNode(m.textContent || ''));
    });
    if (out.normalize) out.normalize();
    const q = (externalSessionsState.esState.searchQuery || '').trim();
    if (!q) {
        _esHitIndex = -1;
        _esUpdateSearchChrome();
        return;
    }
    const root = out.querySelector('.chat-messages') || out;
    _esWrapHits(root, q);
    const hits = _esSearchHits();
    if (!hits.length) {
        _esHitIndex = -1;
        _esUpdateSearchChrome();
        return;
    }
    if (opts && opts.scroll) _esHitIndex = 0;
    else if (_esHitIndex < 0 || _esHitIndex >= hits.length) _esHitIndex = 0;
    _esActivateHit(_esHitIndex, !!(opts && opts.scroll));
}

function _esWrapHits(root, q) {
    const ql = q.toLowerCase();
    const hideThinking = !!(root.closest && root.closest('.external-sessions-pane.es-hide-thinking'));
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
        acceptNode(node) {
            if (!node.nodeValue || !node.nodeValue.toLowerCase().includes(ql)) return NodeFilter.FILTER_REJECT;
            const p = node.parentElement;
            if (!p || p.closest('mark, script, style, .chat-bubble-toolbar, .chat-msg-time')) return NodeFilter.FILTER_REJECT;
            if (hideThinking && p.closest('.es-group-item-thinking')) return NodeFilter.FILTER_REJECT;
            return NodeFilter.FILTER_ACCEPT;
        },
    });
    const nodes = [];
    while (walker.nextNode()) nodes.push(walker.currentNode);
    nodes.forEach(node => {
        const text = node.nodeValue || '';
        const lower = text.toLowerCase();
        const frag = document.createDocumentFragment();
        let i = 0;
        while (i < text.length) {
            const at = lower.indexOf(ql, i);
            if (at < 0) {
                frag.appendChild(document.createTextNode(text.slice(i)));
                break;
            }
            if (at > i) frag.appendChild(document.createTextNode(text.slice(i, at)));
            const mark = document.createElement('mark');
            mark.className = 'es-search-hit';
            mark.textContent = text.slice(at, at + q.length);
            frag.appendChild(mark);
            i = at + q.length;
        }
        if (node.parentNode) node.parentNode.replaceChild(frag, node);
    });
}

function _esRevealHit(mark) {
    let el = mark.parentElement;
    while (el && el.id !== 'esPanelOutput') {
        if (el.classList && (el.classList.contains('es-chip') || el.classList.contains('es-chip-group') || el.classList.contains('es-group-item'))) {
            if (!el.classList.contains('es-chip-open')) {
                el.classList.add('es-chip-open');
                const body = el.querySelector(':scope > .es-chip-body');
                if (body) body.style.display = 'block';
                const arrow = el.querySelector(':scope > .es-chip-head .es-chip-arrow, :scope > .es-group-item-head .es-chip-arrow');
                if (arrow) arrow.textContent = '▾';
            }
        }
        el = el.parentElement;
    }
}

/** 点击左侧会话 → 拉详情、填右栏 */
async function _esSelectSession(sessionId) {
    externalSessionsState.esState.activeSessionId = sessionId;
    _esSaveActiveSession(externalSessionsState.esState.projectId, sessionId);
    _esRenderList();  // 刷一下让高亮生效

    const outEl = document.getElementById('esPanelOutput');
    if (!outEl) return;
    // 渲染会重置 scrollTop（触发 scroll 事件），先把落盘关掉，避免把上一个会话的位置
    // 错记到新会话头上（"加载气泡…"那行 innerHTML 也会归零滚动）。
    _esSuppressScroll = true;
    outEl.innerHTML = `<div style="color:var(--text-muted);padding:16px;">加载气泡…</div>`;

    const pid = externalSessionsState.esState.projectId;
    const prov = externalSessionsState.esState.provider;
    try {
        const data = await api(`/projects/${encodeURIComponent(pid)}/external-sessions/${encodeURIComponent(prov)}/${encodeURIComponent(sessionId)}`);
        if (externalSessionsState.esState.projectId !== pid || externalSessionsState.esState.provider !== prov || externalSessionsState.esState.activeSessionId !== sessionId) return;
        _esRenderSessionDetail(outEl, data);
    } catch (e) {
        _esSuppressScroll = false;  // 失败也要恢复记录，否则之后滚动都不落盘
        if (externalSessionsState.esState.projectId !== pid || externalSessionsState.esState.provider !== prov || externalSessionsState.esState.activeSessionId !== sessionId) return;
        console.error('[external-sessions] detail failed', e);
        outEl.innerHTML = `<div style="color:var(--danger);padding:16px;">加载失败：${escHtml(String(e.message || e))}</div>`;
    }
}

/** 把 session 详情（含 messages）渲染到右栏。复用 .chat-msg / .chat-msg-bubble + formatChatContent */
function _esRenderSessionDetail(outEl, data) {
    const controls = createRenderActions();
    const messages = Array.isArray(data.messages) ? data.messages : [];
    const title = data.title || '(未命名)';
    const headerExtra = data.extra || {};
    const metaParts = [];
    if (headerExtra.forceMode) metaParts.push('mode=' + headerExtra.forceMode);
    if (data.message_count) metaParts.push(data.message_count + ' 条');
    if (data.updated_at) metaParts.push('更新 ' + data.updated_at.slice(0, 19).replace('T', ' '));

    const header = `
        <div class="es-session-header" style="padding:0 0 12px 0;border-bottom:1px solid var(--border);margin-bottom:12px;">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;">
                <div style="font-size:14px;font-weight:600;min-width:0;">${escHtml(title)}</div>
                <button id="esImportBtn" class="btn btn-sm" ${controls.click(() => _esImportToChat())}
                    title="把这段外部会话（文字 + 图片）导入为 ADS 聊天会话，导入后可继续对话">⬇ 导入到 AI 助手</button>
            </div>
            ${headerExtra.subtitle ? `<div style="color:var(--text-muted);font-size:11px;margin-top:4px;">${escHtml(headerExtra.subtitle)}</div>` : ''}
            <div style="color:var(--text-muted);font-size:10px;margin-top:4px;">${metaParts.map(escHtml).join(' · ')}</div>
        </div>`;

    const bubbles = _esRenderMessages(controls, messages);
    const savedPos = _esGetScrollPos(externalSessionsState.esState.activeSessionId);
    const activeQuery = (externalSessionsState.esState.searchQuery || '').trim();

    controls.mount(outEl, header + `<div class="chat-messages" style="display:flex;flex-direction:column;gap:12px;padding:0;">${bubbles}</div>`);

    // 打开过 → 恢复历史位置；首次 → 滚到底（最新消息在底部）。
    // 搜索关键字还在时，优先滚到第一处正文命中，而不是上次离开的位置。
    // rAF 等 innerHTML 落地、布局稳定后再设 scrollTop，否则读到的是旧高度。
    requestAnimationFrame(() => {
        if (activeQuery) {
            _esHighlightOpenSession({ scroll: true });
            _esSuppressScroll = false;
            return;
        }
        if (savedPos !== null) {
            outEl.scrollTop = savedPos;
            _esSuppressScroll = false;
        } else {
            outEl.scrollTop = outEl.scrollHeight;
            // 图片是异步加载的（本地 API 也有一丁点延迟），首帧后再校正一次，
            // 避免底部图片撑高后"到底"变成"差一截"。
            setTimeout(() => {
                outEl.scrollTop = outEl.scrollHeight;
                _esSuppressScroll = false;
            }, 150);
        }
    });
}

/** 把当前查看的外部会话导入为 ADS 聊天会话。弹出范围选择，导入后打开右侧聊天继续对话。 */
function _esImportToChat() {
    const controls = createRenderActions();
    const sid = externalSessionsState.esState && externalSessionsState.esState.activeSessionId;
    if (!sid) { alert('请先在左侧选择一个要导入的会话'); return; }
    _esCloseImportModal();
    const overlay = document.createElement('div');
    overlay.id = 'esImportModal';
    overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.5);z-index:9999;display:flex;align-items:center;justify-content:center;';
    controls.mount(overlay, `
        <div style="background:var(--bg);border:1px solid var(--border);border-radius:8px;padding:16px 18px;min-width:280px;box-shadow:0 8px 30px rgba(0,0,0,.4);">
            <div style="font-size:13px;font-weight:600;margin-bottom:4px;">导入外部会话到 AI 助手</div>
            <div style="font-size:11px;color:var(--text-muted);margin-bottom:12px;">选择导入范围（文字 + 图片都会导入）</div>
            <div style="display:flex;flex-direction:column;gap:8px;">
                <button class="btn" ${controls.click(() => _esDoImport({scope: 'all'}))}>全部导入</button>
                <button class="btn" ${controls.click(() => _esDoImport({scope: 'last_n', n: 50}))}>最近 50 条</button>
                <button class="btn" ${controls.click(() => _esDoImport({scope: 'last_n', n: 100}))}>最近 100 条</button>
                <button class="btn" ${controls.click(() => _esDoImport({scope: 'last_days', days: 7}))}>最近 7 天</button>
                <button class="btn" ${controls.click(() => _esDoImport({scope: 'last_days', days: 30}))}>最近 30 天</button>
                <button class="btn btn-outline" ${controls.click(() => _esCloseImportModal())}>取消</button>
            </div>
        </div>`);
    overlay.addEventListener('click', (e) => { if (e.target === overlay) _esCloseImportModal(); });
    document.body.appendChild(overlay);
}

function _esCloseImportModal() {
    document.getElementById('esImportModal')?.remove();
}

async function _esDoImport(range) {
    _esCloseImportModal();
    const pid = externalSessionsState.esState && externalSessionsState.esState.projectId;
    const sid = externalSessionsState.esState && externalSessionsState.esState.activeSessionId;
    if (!pid || !sid) return;
    const btn = document.getElementById('esImportBtn');
    if (btn) { btn.disabled = true; btn.textContent = '导入中…'; }
    try {
        const r = await api(`/projects/${encodeURIComponent(pid)}/external-sessions/${encodeURIComponent(externalSessionsState.esState.provider)}/${encodeURIComponent(sid)}/import`, {
            method: 'POST',
            body: range,
        });
        // 打开右侧聊天并切到新会话
        projectState.currentChatSessionId = r.session_id;
        if (typeof adsShell !== 'undefined') adsShell.openRight({ tab: 'chat' });
        setTimeout(() => switchChatSession(r.session_id), 0);
    } catch (e) {
        alert('导入失败：' + (e && e.message ? e.message : e));
        if (btn) { btn.disabled = false; btn.textContent = '⬇ 导入到 AI 助手'; }
    }
}

/** 消息列表 → HTML。连续的 thinking/tool_call（Cursor 里同一轮"思考+调用工具"的若干步）
 *  合并成一个分组折叠条（"✦ 思考了 N 轮 · M 步"），而不是每条单独占一行——
 *  否则一轮里 4、5 个工具调用会堆成一长条 chip 列表，和参考截图的单行汇总不符。
 *  text/user/system 消息还是各自独立一行。*/
function _esRenderMessages(controls, messages) {
    const out = [];
    let i = 0;
    while (i < messages.length) {
        const kind = messages[i].kind || 'text';
        if (kind === 'files_changed') {
            out.push(_esRenderFilesChanged(controls, messages[i]));
            i++;
            continue;
        }
        if (kind === 'thinking' || kind === 'tool_call') {
            const cluster = [];
            while (i < messages.length && ((messages[i].kind || 'text') === 'thinking' || (messages[i].kind || 'text') === 'tool_call')) {
                cluster.push(messages[i]);
                i++;
            }
            out.push(_esRenderGroup(controls, cluster));
        } else {
            out.push(_esRenderBubble(controls, messages[i]));
            i++;
        }
    }
    return out.join('');
}

/** 「N Files Changed」卡片：后端把每轮 edit_file_v2 前后内容 blob diff 出每文件 +/- 行数，
 *  合成 kind=files_changed 的消息插在轮尾（对齐 Cursor 原生 UI）。
 *  点文件行展开行内 diff（Cursor Review 同款：行号 + 绿增红删 + 未改动折叠条）。*/

function _esHljsLangFor(name) {
    const ext = (String(name || '').match(/\.([a-zA-Z0-9]+)$/) || [])[1] || '';
    const map = {
        cpp: 'cpp', cc: 'cpp', cxx: 'cpp', h: 'cpp', hpp: 'cpp', hh: 'cpp', c: 'c',
        cs: 'csharp', py: 'python', js: 'javascript', mjs: 'javascript', jsx: 'javascript',
        ts: 'typescript', tsx: 'typescript', java: 'java', go: 'go', rs: 'rust',
        rb: 'ruby', php: 'php', swift: 'swift', kt: 'kotlin', sh: 'bash', ps1: 'powershell',
        html: 'xml', xml: 'xml', json: 'json', yaml: 'yaml', yml: 'yaml', ini: 'ini',
        md: 'markdown', css: 'css', sql: 'sql', lua: 'lua',
        uplugin: 'json', uproject: 'json',
    };
    return map[ext.toLowerCase()] || '';
}

function _esHlLine(text, lang) {
    if (lang && typeof hljs !== 'undefined') {
        try { return hljs.highlight(text, { language: lang }).value; } catch (e) {}
    }
    return escHtml(text);
}

/** 单文件 unified diff → Cursor Review 风格 HTML。
 *  hunk 间/前后的未改动行渲染成 "N unmodified lines" 折叠条（n=3 diff 里没有这些行的
 *  内容，所以只显示条数不可展开）；@@ 头只用于行号定位，不渲染。 */
function _esRenderFileDiff(f) {
    const diff = String(f.diff || '');
    if (!diff.trim()) return '<div class="es-diff-empty">（无 diff 内容）</div>';
    const lang = _esHljsLangFor(f.file || f.path || '');
    const lines = diff.replace(/\r\n/g, '\n').split('\n');
    const afterLines = f.after_lines || 0;

    let oldLn = 0, newLn = 0;
    let lastOld = null, lastNew = null;
    let firstHunkSeen = false;
    const out = [];

    const gapBar = (n) => {
        if (n > 0) out.push(`<div class="es-diff-gap">⌄ ${n} unmodified lines ⌃</div>`);
    };
    const row = (cls, ln, text) => {
        out.push(`<div class="es-diff-row ${cls}"><span class="es-diff-ln">${ln || ''}</span><span class="es-diff-code">${_esHlLine(text, lang)}</span></div>`);
    };

    for (let i = 0; i < lines.length; i++) {
        const raw = lines[i];
        if (raw.startsWith('@@')) {
            const m = raw.match(/@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?/);
            if (!m) continue;
            const oStart = parseInt(m[1], 10), nStart = parseInt(m[3], 10);
            gapBar(lastOld !== null ? oStart - lastOld - 1 : oStart - 1);
            oldLn = oStart - 1;
            newLn = nStart - 1;
            firstHunkSeen = true;
            continue;
        }
        if (raw.startsWith('diff --git ') || raw.startsWith('index ') || raw.startsWith('--- ') || raw.startsWith('+++ ')) continue;
        if (raw.startsWith('\\ No newline')) continue;
        if (raw.startsWith('+')) {
            newLn += 1; row('add', newLn, raw.slice(1));
        } else if (raw.startsWith('-')) {
            oldLn += 1; row('del', oldLn, raw.slice(1));
        } else if (raw === '' && i === lines.length - 1) {
            continue;   // split 尾部的空串，不是内容
        } else {
            oldLn += 1; newLn += 1; row('ctx', newLn, raw.startsWith(' ') ? raw.slice(1) : raw);
        }
        lastOld = oldLn; lastNew = newLn;
    }
    // 末尾空隙：用 after 文件总行数倒推（is_new 文件 before 为空，无前导空隙）
    if (firstHunkSeen && afterLines > newLn) gapBar(afterLines - newLn);

    return `<div class="es-diff-body">${out.join('')}</div>`;
}

function _esToggleFcDiff(f, rowEl) {
    const body = rowEl.nextElementSibling;
    if (!f || !body) return;
    const arrow = rowEl.querySelector('.es-fc-arrow');
    if (body.style.display === 'none') {
        body.innerHTML = _esRenderFileDiff(f);
        body.style.display = '';
        rowEl.classList.add('open');
        if (arrow) arrow.textContent = '▾';
    } else {
        body.style.display = 'none';
        rowEl.classList.remove('open');
        if (arrow) arrow.textContent = '▸';
    }
}

function _esRenderFilesChanged(controls, m) {
    const tcs = Array.isArray(m.tool_calls) ? m.tool_calls : [];
    const data = (tcs.length && tcs[0] && tcs[0].data) ? tcs[0].data : {};
    const files = Array.isArray(data.files) ? data.files : [];
    if (!files.length) return '';
    const rows = files.map(f => {
        const name = f.file || f.path || '(unknown)';
        const rawPath = f.path || name;
        const ext = (name.match(/\.([a-zA-Z0-9]+)$/) || [])[1] || '';
        const badge = f.is_new
            ? '<span class="es-fc-badge es-fc-new">C</span>'
            : `<span class="es-fc-badge">${escHtml(ext.slice(0, 3).toUpperCase())}</span>`;
        const stats = `${f.added ? `<span class="es-fc-add">+${f.added}</span>` : ''}${f.removed ? `<span class="es-fc-del">-${f.removed}</span>` : ''}`;
        const hasDiff = !!(f.diff && f.diff.trim());
        const rowTitle = hasDiff ? '点击展开/收起 diff' : escapeHtml(rawPath);
        return `<div class="es-fc-row${hasDiff ? ' has-diff' : ''}" draggable="true" data-file-path="${escapeHtml(rawPath)}" title="${rowTitle}"${hasDiff ? ` ${controls.click((_event, node) => _esToggleFcDiff(f, node))}` : ''}>` +
            `${hasDiff ? '<span class="es-fc-arrow">▸</span>' : ''}${badge}` +
            `<span class="es-fc-name">${escHtml(name)}</span><span class="es-fc-stats">${stats}</span>` +
            `<span class="es-fc-jump" draggable="true" data-file-path="${escapeHtml(rawPath)}" title="在仓库中打开" ${controls.click(event => { event.stopPropagation(); openRepoFileFromChat(rawPath); })}>↗</span></div>` +
            (hasDiff ? '<div class="es-fc-diff" style="display:none;"></div>' : '');
    }).join('');
    return `
        <div class="chat-msg assistant" data-kind="files_changed">
            <div class="chat-msg-content">
                <div class="es-files-changed">
                    <div class="es-fc-head"><span>${files.length} Files Changed</span><span class="es-fc-review">Review</span></div>
                    ${rows}
                </div>
                ${_esMsgTime(m)}
            </div>
        </div>`;
}

/** 一组连续 thinking/tool_call → 单行汇总折叠条，展开后按原顺序堆叠每一步的 chip。*/
function _esRenderGroup(controls, cluster) {
    const first = cluster[0] || {};
    const role = (first.role === 'user' || first.role === 'assistant') ? first.role : 'assistant';
    const rounds = cluster.filter(m => (m.kind || 'text') === 'thinking').length;
    const steps = cluster.filter(m => (m.kind || 'text') === 'tool_call').length;
    const parts = [];
    if (rounds > 0) parts.push(`思考了 ${rounds} 轮`);
    if (steps > 0) parts.push(`${steps} 步`);
    const label = parts.join(' · ') || '处理中';
    let stepNo = 0;
    const body = cluster.map(m => {
        const kind = m.kind || 'text';
        if (kind === 'thinking') return _esRenderGroupThinkingItem(controls, m);
        stepNo++;
        return _esRenderGroupToolItem(controls, m, stepNo);
    }).join('');

    return `
        <div class="chat-msg ${role}" data-kind="group">
            <div class="chat-msg-content">
                <div class="es-chip es-chip-group" ${controls.click((event, node) => _esToggleChip(node, event))}>
                    <div class="es-chip-head"><span class="es-chip-arrow">▸</span><span>✦ ${escHtml(label)}</span></div>
                    <div class="es-chip-body" style="display:none;">${body}</div>
                </div>
                ${_esMsgTime(first)}
            </div>
        </div>`;
}

/** 消息时间戳 → 小字 .chat-msg-time（没有 created_at 就返回空串，不占位）。*/
function _esMsgTime(m) {
    if (!m || !m.created_at) return '';
    return `<div class="chat-msg-time">${formatTime(m.created_at)}</div>`;
}

/** 单条消息 → 外层 .chat-msg 行（独立消息用，分组内部走 _esRenderBubbleInner 不要这层外壳）。
 *  foldable 内容（JSON 快照 / 系统通知）即便挂在 user-role 的 bubble 上，实际也是"系统/AI 侧
 *  状态产出"而不是用户敲的话，所以外壳按 assistant 画（靠左、无紫色高亮），不跟着 m.role 走。*/
function _esRenderBubble(controls, m) {
    const content = typeof m.content === 'string' ? m.content : '';
    const foldable = _esDetectFoldableText(content);
    const role = foldable ? 'assistant' : ((m.role === 'user' || m.role === 'assistant') ? m.role : 'assistant');
    const kind = m.kind || 'text';
    const toolbarHtml = (role === 'assistant' && !foldable && content && content.trim())
        ? _buildChatBubbleToolbarHtml(controls, externalSessionsState.esState.projectId || projectState.currentProjectId)
        : '';
    return `
        <div class="chat-msg ${role}" data-kind="${kind}">
            <div class="chat-msg-content">${_esRenderBubbleInner(controls, m, foldable)}${toolbarHtml}${_esMsgTime(m)}</div>
        </div>`;
}

/** 单条消息 → 气泡本体（不含 .chat-msg 外壳）。只用于 text（thinking/tool_call 走分组渲染，
 *  见 _esRenderGroupThinkingItem / _esRenderGroupToolItem）。
 *  foldable 命中时不套 .chat-msg-bubble（那层是给"一段话"用的大圆角实色面板，结构化折叠条
 *  本来就该跟分组条 .es-chip-group 一样紧凑），chip 自己的 .es-chip-json 已经够用。*/
function _esRenderBubbleInner(controls, m, foldable) {
    const content = typeof m.content === 'string' ? m.content : '';
    const imagesHtml = _esRenderImages(controls, m.images);
    if (foldable === undefined) foldable = _esDetectFoldableText(content);
    if (foldable) {
        const chip = foldable.kind === 'json'
            ? _esRenderJsonChip(controls, foldable.data)
            : _esRenderNotificationChip(controls, foldable.raw);
        return imagesHtml + chip;
    }
    const bubbleInner = content
        ? formatChatContent(controls, content)
        : (imagesHtml ? '' : '<span style="color:var(--text-muted);font-style:italic;">（空消息）</span>');
    return `<div class="chat-msg-bubble">${imagesHtml}${bubbleInner}</div>`;
}

/** 有些气泡整条就是一大块结构化内容（代码审查 JSON 结果、任务完成系统通知包裹文本），
 *  不是"给人读的对话"，是"状态快照"——不折叠的话会撑成一个巨大的纯色面板。
 *  命中就折叠成一行摘要，点开才展示全文。*/
function _esDetectFoldableText(content) {
    const trimmed = (content || '').trim();
    if (!trimmed) return null;
    const looksJson = (trimmed[0] === '{' && trimmed[trimmed.length - 1] === '}')
        || (trimmed[0] === '[' && trimmed[trimmed.length - 1] === ']');
    if (looksJson) {
        try {
            const data = JSON.parse(trimmed);
            if (data && typeof data === 'object') return { kind: 'json', data };
        } catch (e) { /* 不是合法 JSON，走普通气泡渲染 */ }
    }
    if (trimmed.includes('<system_notification>')) {
        return { kind: 'notification', raw: trimmed };
    }
    return null;
}

/** JSON 块 → 折叠条。摘要行尽量从常见字段里挑（target_id/task_id/title/状态/findings 数量），
 *  挑不出有意义的就退回显示前几个 key。findings 数组再按条折叠（复用工具步骤那套点击展开样式）。*/
function _esRenderJsonChip(controls, data) {
    if (Array.isArray(data)) {
        const label = `JSON 数组 · ${data.length} 项`;
        const body = `<pre style="margin:0;background:rgba(0,0,0,.2);padding:8px;border-radius:4px;
            font-size:10px;overflow:auto;max-height:400px;white-space:pre-wrap;">${escHtml(JSON.stringify(data, null, 2))}</pre>`;
        return _esWrapJsonChip(controls, label, body);
    }
    const parts = [];
    if (data.target_id) parts.push(String(data.target_id));
    if (data.task_id !== undefined) parts.push('#' + data.task_id);
    if (data.title) parts.push(String(data.title));
    if (data.status) parts.push(String(data.status));
    if (typeof data.findings_count === 'number') parts.push(data.findings_count + ' 条发现');
    else if (Array.isArray(data.findings)) parts.push(data.findings.length + ' 条发现');
    const label = parts.length ? parts.join(' · ') : ('JSON · ' + Object.keys(data).slice(0, 4).join(', '));

    let body;
    if (Array.isArray(data.findings) && data.findings.length > 0) {
        const metaObj = {};
        Object.keys(data).forEach(k => { if (k !== 'findings') metaObj[k] = data[k]; });
        const metaHtml = Object.keys(metaObj).length
            ? `<pre style="margin:0 0 8px;background:rgba(0,0,0,.2);padding:6px;border-radius:4px;
                font-size:10px;overflow:auto;white-space:pre-wrap;">${escHtml(JSON.stringify(metaObj, null, 2))}</pre>`
            : '';
        body = metaHtml + data.findings.map((f, idx) => _esRenderFindingItem(controls, f, idx + 1)).join('');
    } else {
        body = `<pre style="margin:0;background:rgba(0,0,0,.2);padding:8px;border-radius:4px;
            font-size:10px;overflow:auto;max-height:400px;white-space:pre-wrap;">${escHtml(JSON.stringify(data, null, 2))}</pre>`;
    }
    return _esWrapJsonChip(controls, label, body);
}

/** findings[] 单条 → 编号折叠行：severity + finding_type + file:line_range 做摘要，点开看全文。 */
function _esRenderFindingItem(controls, f, idx) {
    if (!f || typeof f !== 'object') {
        return `<div style="margin:4px 0;font-size:11px;color:var(--text-muted);">${idx}. ${escHtml(JSON.stringify(f))}</div>`;
    }
    const sev = f.severity || '';
    const sevColor = sev === 'P0' ? '#f87171' : sev === 'P1' ? '#fbbf24' : 'var(--text-muted)';
    const headParts = [f.finding_type, f.file ? (f.file + (f.line_range ? ':' + f.line_range : '')) : ''].filter(Boolean);
    const body = `<pre style="margin:4px 0 0;background:rgba(0,0,0,.2);padding:6px;border-radius:4px;
        font-size:10px;overflow:auto;max-height:300px;white-space:pre-wrap;">${escHtml(JSON.stringify(f, null, 2))}</pre>`;
    return `
        <div class="es-group-item es-group-item-tool" ${controls.click((event, node) => _esToggleChip(node, event))}>
            <div class="es-group-item-head">
                <span class="es-chip-arrow">▸</span>
                <span class="es-group-step">${idx}</span>
                ${sev ? `<span style="color:${sevColor};font-size:10px;font-weight:600;">${escHtml(sev)}</span>` : ''}
                <span class="es-group-preview">${escHtml(headParts.join(' · '))}</span>
            </div>
            <div class="es-chip-body" style="display:none;">${body}</div>
        </div>`;
}

/** 系统通知包裹文本（<timestamp>/<system_notification>/<task>...）→ 折叠成一行，从里面抠
 *  title/status/task_id 几个常见字段拼摘要，挑不出来就显示通用标签，点开看原文。 */
function _esRenderNotificationChip(controls, raw) {
    const titleM = raw.match(/title:\s*(.+)/);
    const statusM = raw.match(/status:\s*(.+)/);
    const idM = raw.match(/task_id:\s*(.+)/);
    const parts = [];
    if (statusM) {
        const st = statusM[1].trim();
        parts.push(st === 'success' ? '✓ 完成' : st);
    }
    if (titleM) parts.push(titleM[1].trim());
    if (idM) parts.push('#' + idM[1].trim());
    const label = parts.length ? parts.join(' · ') : '系统通知';
    const body = `<pre style="margin:0;background:rgba(0,0,0,.2);padding:8px;border-radius:4px;
        font-size:10px;overflow:auto;max-height:300px;white-space:pre-wrap;">${escHtml(raw)}</pre>`;
    return _esWrapJsonChip(controls, '🔔 ' + label, body);
}

function _esWrapJsonChip(controls, label, bodyHtml) {
    return `
        <div class="es-chip es-chip-json" ${controls.click((event, node) => _esToggleChip(node, event))}>
            <div class="es-chip-head"><span class="es-chip-arrow">▸</span><span>${escHtml(label)}</span></div>
            <div class="es-chip-body" style="display:none;">${bodyHtml}</div>
        </div>`;
}

/** 消息附带的图（粘贴截图等）→ 一排缩略图，点击在主舞台开一个图片 Tab 看原图（不再弹新窗口）。
 *  二进制走当前项目、来源和会话对应的 images 端点。*/
function _esRenderImages(controls, images) {
    if (!Array.isArray(images) || images.length === 0) return '';
    const pid = externalSessionsState.esState.projectId;
    const sessionId = externalSessionsState.esState.activeSessionId;
    const provider = externalSessionsState.esState.provider;
    const imgs = images.map(img => {
        if (!img || !img.uuid) return '';
        const url = `/api/projects/${encodeURIComponent(pid)}/external-sessions/${encodeURIComponent(provider)}/${encodeURIComponent(sessionId)}/images/${encodeURIComponent(img.uuid)}`;
        return `<img src="${url}"
            ${controls.click(() => adsShell.openMain({type:'image', sessionId, uuid:img.uuid, projectId:pid, provider}))}
            style="max-width:260px;max-height:200px;border-radius:6px;border:1px solid var(--border);
                   object-fit:contain;cursor:zoom-in;" />`;
    }).join('');
    return `<div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:6px;">${imgs}</div>`;
}

/** 分组内一条 thinking → 左边绿色小圆点 + 正文，不折叠（思考内容本来就不长，组本身已经可折叠）。*/
function _esRenderGroupThinkingItem(controls, m) {
    const content = typeof m.content === 'string' ? m.content : '';
    const body = content
        ? formatChatContent(controls, content)
        : '<span style="font-style:italic;">（空思考）</span>';
    return `
        <div class="es-group-item es-group-item-thinking">
            <span class="es-group-dot es-group-dot-thinking"></span>
            <div class="es-group-item-text">${body}</div>
        </div>`;
}

/** 分组内一条 tool_call → 序号 + 工具名 + 状态 + 结果单行预览 + 路径提示；整行点开看完整参数/结果。*/
function _esRenderGroupToolItem(controls, m, stepNo) {
    const main = (Array.isArray(m.tool_calls) ? m.tool_calls[0] : null) || {};
    const data = main.data || {};
    const name = data.name || 'tool';
    const status = data.status || '';
    const rawArgs = data.rawArgs || '';
    const result = data.result || '';

    const argsBlock = rawArgs
        ? `<div style="margin-top:6px;"><span style="color:var(--text-muted);font-size:10px;">参数：</span>
            <pre style="margin:4px 0;background:rgba(0,0,0,.2);padding:6px;border-radius:4px;
                 font-size:10px;overflow:auto;max-height:200px;white-space:pre-wrap;">${escHtml(_esTryPrettyJson(rawArgs))}</pre></div>`
        : '';
    const resultBlock = result
        ? `<div style="margin-top:6px;"><span style="color:var(--text-muted);font-size:10px;">返回：</span>
            <pre style="margin:4px 0;background:rgba(0,0,0,.2);padding:6px;border-radius:4px;
                 font-size:10px;overflow:auto;max-height:300px;white-space:pre-wrap;">${escHtml(_esTryPrettyJson(result))}</pre></div>`
        : '';

    // 其余 tool_calls（toolResults / assistantSuggestedDiffs / interpreterResults 等）用通用折叠块兜底
    const extras = Array.isArray(m.tool_calls) ? m.tool_calls.filter(tc => tc !== m.tool_calls[0]) : [];
    let extrasBlock = '';
    if (extras.length > 0) {
        const extrasJson = escHtml(JSON.stringify(extras, null, 2));
        extrasBlock = `
            <details style="margin-top:8px;">
                <summary style="cursor:pointer;color:var(--text-muted);font-size:10px;">附加 (${extras.length})</summary>
                <pre style="margin-top:6px;background:rgba(0,0,0,.2);padding:8px;border-radius:4px;
                     font-size:10px;overflow:auto;max-height:300px;white-space:pre-wrap;">${extrasJson}</pre>
            </details>`;
    }
    const bodyHtml = argsBlock + resultBlock + extrasBlock
        || '<span style="color:var(--text-muted);font-style:italic;">（无详情）</span>';

    const statusMark = status === 'completed' ? '<span class="es-group-ok">✓</span>'
        : (status ? `<span class="es-chip-status">· ${escHtml(status)}</span>` : '');
    const preview = _esResultPreview(result);
    const pathHint = _esExtractPathHint(rawArgs);

    return `
        <div class="es-group-item es-group-item-tool" ${controls.click((event, node) => _esToggleChip(node, event))}>
            <div class="es-group-item-head">
                <span class="es-chip-arrow">▸</span>
                <span class="es-group-step">${stepNo}</span>
                <span class="es-group-dot es-group-dot-tool"></span>
                <code>${escHtml(name)}</code>
                ${statusMark}
                ${preview ? `<span class="es-group-preview">${escHtml(preview)}</span>` : ''}
                ${pathHint ? `<span class="es-group-path" draggable="true" data-file-path="${escHtml(pathHint)}" title="${escHtml(pathHint)}">${escHtml(pathHint)}</span>` : ''}
            </div>
            <div class="es-chip-body" style="display:none;">${bodyHtml}</div>
        </div>`;
}

/** result 文本压成单行预览，给工具步骤那一行当"干了啥"的提示（不弹详情就能扫一眼）。*/
function _esResultPreview(result) {
    if (!result) return '';
    const oneLine = String(result).replace(/\s+/g, ' ').trim();
    if (!oneLine) return '';
    return oneLine.length > 60 ? oneLine.slice(0, 60) + '…' : oneLine;
}

/** 从 rawArgs 里扒一个看起来像路径的字段，显示在工具步骤行末尾（Cursor 原版会显示 "path: ..."）。*/
function _esExtractPathHint(rawArgs) {
    if (!rawArgs) return '';
    try {
        const obj = typeof rawArgs === 'string' ? JSON.parse(rawArgs) : rawArgs;
        if (obj && typeof obj === 'object') {
            const key = ['path', 'file', 'target_file', 'relative_workspace_path', 'filePath', 'file_path']
                .find(k => obj[k]);
            if (key) return String(obj[key]);
        }
    } catch (e) { /* 不是 JSON 就没有路径提示，静默跳过 */ }
    return '';
}

/** chip 点击展开/收起。点在"这个 chip 自己"已展开的内容里（代码块、链接、嵌套的子 chip）不应该
 *  再触发收起——但嵌套 chip（如 group 展开后里头的工具步骤）要能各自独立展开，所以不能像之前那样
 *  用 closest('.es-chip-body') 一路找到祖先的 body 就拦截（那样点里面任何一个子项都会先被祖先
 *  判定"点在展开内容里"而拦下）。改成只认 el 自己的 body：点击目标是 el 自己 body 的后代才拦截，
 *  冒泡到祖先 chip 时，祖先用它自己的（更大的）body 再判一次，自然地把"收起自己"挡掉、
 *  但不影响子 chip 刚才已经完成的 toggle。*/
function _esToggleChip(el, event) {
    const body = el.querySelector('.es-chip-body');
    if (event && event.target && body && body.contains(event.target)) return;
    const open = el.classList.toggle('es-chip-open');
    const arrow = el.querySelector('.es-chip-arrow');
    if (arrow) arrow.textContent = open ? '▾' : '▸';
    if (body) body.style.display = open ? 'block' : 'none';
}

/** 若字符串是合法 JSON，格式化成缩进；否则原样返回。给 rawArgs / result 用 */
function _esTryPrettyJson(s) {
    if (typeof s !== 'string') return String(s);
    const trimmed = s.trim();
    if (!trimmed || (trimmed[0] !== '{' && trimmed[0] !== '[')) return s;
    try {
        return JSON.stringify(JSON.parse(trimmed), null, 2);
    } catch {
        return s;
    }
}

/** 左右分栏拖拽（照抄 _tasksPanelResizeStart，id 换前缀，localStorage key 换 esPanelListW） */
function _esPanelResizeStart(e) {
    e.preventDefault();
    const listEl    = document.getElementById('esPanelList');
    const resizerEl = document.getElementById('esPanelResizer');
    if (!listEl) return;

    const startX = e.clientX;
    const startW = listEl.offsetWidth;
    resizerEl.style.background = 'var(--primary)';

    const onMove = (ev) => {
        const newW = Math.max(180, Math.min(500, startW + ev.clientX - startX));
        listEl.style.width = newW + 'px';
    };
    const onUp = () => {
        resizerEl.style.background = '';
        document.removeEventListener('mousemove', onMove);
        document.removeEventListener('mouseup', onUp);
        try { localStorage.setItem('esPanelListW', listEl.offsetWidth); } catch {}
    };
    document.addEventListener('mousemove', onMove);
    document.addEventListener('mouseup', onUp);
}

function _esRestoreListWidth() {
    const w = parseInt(localStorage.getItem('esPanelListW') || '260', 10);
    const listEl = document.getElementById('esPanelList');
    if (listEl && w >= 180 && w <= 500) listEl.style.width = w + 'px';
}

/** 图片查看器：滚轮缩放（以光标为中心）、左键拖动平移、双击复位。
 *  容器是 .main-ws-img（flex 居中），缩放/平移用 translate+scale 叠加在"适配窗口"的
 *  原始尺寸上，transform-origin 取图片中心；container 设 overflow:hidden 负责裁剪。
 *  scale=1 即"适配窗口"，往下不再缩小（MIN=1），往上最多放大 12 倍。*/
function _esInitImageViewer(container) {
    if (!container) return;
    const img = container.querySelector('img');
    if (!img) return;

    let scale = 1, tx = 0, ty = 0;
    const MIN = 1, MAX = 12;

    let badge = container.querySelector('.es-image-zoom');
    if (!badge) {
        badge = document.createElement('div');
        badge.className = 'es-image-zoom';
        container.appendChild(badge);
    }

    let dragging = false, startX = 0, startY = 0, startTx = 0, startTy = 0;

    function apply() {
        img.style.transform = `translate(${tx}px, ${ty}px) scale(${scale})`;
        badge.textContent = Math.round(scale * 100) + '%';
        badge.style.display = (scale === 1 && tx === 0 && ty === 0) ? 'none' : '';
        img.draggable = (scale === 1 && tx === 0 && ty === 0);
        container.style.cursor = dragging ? 'grabbing' : (scale > 1 ? 'grab' : 'zoom-in');
    }

    img.style.userSelect = 'none';
    container.style.touchAction = 'none';  // 触屏/触控板也走拖动，别触发浏览器手势

    // 滚轮缩放：以光标为锚点，缩放后光标下的像素尽量不动
    container.addEventListener('wheel', (e) => {
        e.preventDefault();
        const rect = container.getBoundingClientRect();
        const mx = e.clientX - (rect.left + rect.width / 2);
        const my = e.clientY - (rect.top + rect.height / 2);
        // deltaY 各浏览器/触控板差异大，用指数归一化：一格鼠标滚轮约 ±100 → 约 1.16 倍
        const factor = Math.pow(1.0015, -e.deltaY);
        const next = Math.min(MAX, Math.max(MIN, scale * factor));
        const k = next / scale;
        tx = mx - (mx - tx) * k;
        ty = my - (my - ty) * k;
        scale = next;
        apply();
    }, { passive: false });

    container.addEventListener('pointerdown', (e) => {
        if (e.button !== 0 || (scale === 1 && tx === 0 && ty === 0)) return;
        dragging = true;
        startX = e.clientX; startY = e.clientY;
        startTx = tx; startTy = ty;
        container.setPointerCapture(e.pointerId);
        apply();
        e.preventDefault();
    });
    container.addEventListener('pointermove', (e) => {
        if (!dragging) return;
        tx = startTx + (e.clientX - startX);
        ty = startTy + (e.clientY - startY);
        apply();
    });
    const endDrag = () => {
        if (!dragging) return;
        dragging = false;
        apply();
    };
    container.addEventListener('pointerup', endDrag);
    container.addEventListener('pointercancel', endDrag);

    container.addEventListener('dblclick', () => {
        scale = 1; tx = 0; ty = 0;
        apply();
    });

    apply();
}

export {
    _esEvictPane,
    _esInitImageViewer,
    _mountExternalSessionsPane,
};
