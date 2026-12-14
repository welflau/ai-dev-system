import { API, _persistChatWorkspace } from '../app.js';
import { attachTicketAssignments } from './ticket-assignments.js';
import { getStatusLabel, showToast } from './agents.js';
import { api, originalApi, requestRaw } from './api.js';
import { appendMcpActionCard } from './automation.js';
import {
    _buildAnyActionCardHtml, _buildChatBubbleToolbarHtml, _chatThinkingFinish,
    _renderConfirmProjectCard, appendChatBubble, appendGroupAgentBubble,
} from './chat-compose.js';
import {
    _previewAttachedDocText, clearJobSelection, formatAssistantChatContent, formatChatContent, generatedToolImages, selectTicketForChat,
    showChatWelcome,
} from './chat-files.js';
import { _loadGlobalChatFromStorage, setChatMode, toggleChatPanel } from './chat-panel.js';
import { closeChatSessionInfo, syncChatSessionInfo } from './chat-session-info.js';
import {
    appendToolStep, decorateToolStep, refreshActivityGroup, settleUnconfirmedTools, toolFailed, toolResultToggle,
    tracePanelHeader, traceRoundHeader, setTracePanelOpen, setTraceRoundOpen,
} from './chat-tool-groups.js';
import {
    _CLI_TASKS_MEM, _cliClearMem, _cliSessionAdoptTurnId, _cliTaskRegister, _cliTaskUpdate,
    _formatAicrIssues, _formatToolResult, _jumpToCliTask, _openTicketTasksPanel,
    _refreshTasksPanel, showToolOutputModal,
} from './chat-thinking.js';
import { _AGENT_MENTIONS, autoResizeChatInput, getStatusColor, scrollChatToBottom } from './commands.js';
import { createRenderActions } from './dom/list-controls.js';
import { escHtml, escapeHtml } from './dom/text.js';
import {
    _agentDisplayInfo, _buildTicketAssistantAvatar, _buildTicketCommentAsChatMsg,
    _buildTicketCommentEl, _buildTicketEventEl, _buildTicketThinkingEl, _openFeedReplyBox,
    _renderBoardSummary, _syncGroupBoardPlacement, _toggleTicketBubble, startNewGroupChat,
} from './group-chat.js';
import { _buildAssistantAvatar, _msgLlmMeta, showAgentLlmConfigModal } from './model-settings.js';
import { _chatLoadStale, _chatLoadStart, _looksLikeFsPath, _markChatRendered } from './navigation.js';
import { chatState, projectState, ticketState } from './state.js';
import { toggleTicketFullscreen } from './ticket-artifacts.js';
import { _TOOL_LABELS, _extractArgsHint } from './tool-labels.js';
import { formatTime } from './workspace-files.js';

// ==================== v0.20 多会话管理 ====================

/** 获取当前 session API 前缀 */
function _sessionApiBase() {
    return projectState.currentProjectId
        ? `/projects/${projectState.currentProjectId}/chat`
        : `/chat`;
}

/** 新建会话并切换到它 */
async function newChatSession() {
    const tok = _chatLoadStart();
    try {
        const data = await api(`${_sessionApiBase()}/sessions`, { method: 'POST', body: {} });
        if (_chatLoadStale(tok)) return;
        projectState.currentChatSessionId = data.id;
        _updateChatPanelSessionTitle(data.id);   // 空会话：清掉上一个会话的标题小字
        refreshSessionMaterials();
        chatState.chatHistory = [];
        const container = document.getElementById('chatMessages');
        if (container) container.innerHTML = '';
        showChatWelcome();
        _persistChatWorkspace();
        // 关闭历史面板
        const panel = document.getElementById('chatHistoryPanel');
        if (panel) panel.style.display = 'none';
    } catch (e) {
        console.warn('[session] 新建会话失败', e);
    }
}

/** 打开/关闭历史对话面板 */
/** 历史面板已打开时，刷新 Running 状态徽章（不重新请求接口）*/
function _refreshHistoryRunningState() {
    const panel = document.getElementById('chatHistoryPanel');
    if (!panel || panel.style.display === 'none') return;
    // 轻量更新：只改 Running 徽章，不重建整个列表
    panel.querySelectorAll('.chat-history-item').forEach(el => {
        const sessionId = el.dataset.sessionId;
        if (!sessionId) return;
        let badge = el.querySelector('.hi-running');
        if (sessionId === projectState.currentChatSessionId && chatState.chatSending) {
            if (!badge) {
                badge = document.createElement('span');
                badge.className = 'hi-running';
                badge.style.cssText = 'font-size:10px;color:var(--ads-c-34d058);margin-left:4px;white-space:nowrap;';
                badge.textContent = '● Running';
                el.querySelector('.hi-title')?.after(badge);
            }
        } else {
            badge?.remove();
        }
    });
}

async function toggleChatHistory() {
    const panel = document.getElementById('chatHistoryPanel');
    if (!panel) return;
    closeChatSessionInfo();
    // 关闭记忆面板
    document.getElementById('memoryPanel')?.style && (document.getElementById('memoryPanel').style.display = 'none');
    document.getElementById('sessionMaterialsPanel')?.style && (document.getElementById('sessionMaterialsPanel').style.display = 'none');
    if (panel.style.display === 'none') {
        panel.style.display = 'flex';
        await loadChatSessions();
    } else {
        panel.style.display = 'none';
    }
}

// ==================== 记忆管理面板 ====================

let _memoryFilter = 'all';

async function toggleMemoryPanel() {
    const panel = document.getElementById('memoryPanel');
    if (!panel) return;
    closeChatSessionInfo();
    // 关闭历史面板
    document.getElementById('chatHistoryPanel')?.style && (document.getElementById('chatHistoryPanel').style.display = 'none');
    document.getElementById('sessionMaterialsPanel')?.style && (document.getElementById('sessionMaterialsPanel').style.display = 'none');
    if (panel.style.display === 'none') {
        panel.style.display = 'flex';
        panel.style.flexDirection = 'column';
        await loadMemoryPanel('', _memoryFilter);
    } else {
        panel.style.display = 'none';
    }
}

let _sessionMaterialsCache = [];

function _closeChatOverlayPanels(exceptId) {
    ['memoryPanel', 'chatHistoryPanel', 'sessionMaterialsPanel'].forEach(id => {
        if (id === exceptId) return;
        const el = document.getElementById(id);
        if (el) el.style.display = 'none';
    });
}

async function toggleSessionMaterials() {
    const panel = document.getElementById('sessionMaterialsPanel');
    if (!panel) return;
    closeChatSessionInfo();
    _closeChatOverlayPanels('sessionMaterialsPanel');
    if (panel.style.display === 'none') {
        panel.style.display = 'flex';
        panel.style.flexDirection = 'column';
        await refreshSessionMaterials();
    } else {
        panel.style.display = 'none';
    }
}

async function refreshSessionMaterials() {
    const tok = _chatLoadStart();
    const sid = projectState.currentChatSessionId;
    if (!sid) {
        _sessionMaterialsCache = [];
        _renderSessionMaterialsPanel();
        _updateMaterialsBadge();
        return;
    }
    try {
        const data = await api(`${_sessionApiBase()}/sessions/${sid}/materials`);
        if (_chatLoadStale(tok) || sid !== projectState.currentChatSessionId) return;
        _sessionMaterialsCache = data.materials || [];
    } catch (e) {
        if (_chatLoadStale(tok) || sid !== projectState.currentChatSessionId) return;
        _sessionMaterialsCache = [];
    }
    _renderSessionMaterialsPanel();
    _updateMaterialsBadge();
}

function _updateMaterialsBadge() {
    const badge = document.getElementById('chatMaterialsBadge');
    if (!badge) return;
    const n = _sessionMaterialsCache.filter(m => m.status !== 'deleted').length;
    badge.textContent = n;
    badge.style.display = n ? '' : 'none';
}

function _renderSessionMaterialsPanel() {
    const controls = createRenderActions();
    const list = document.getElementById('sessionMaterialsList');
    if (!list) return;
    const items = _sessionMaterialsCache.filter(m => m.status !== 'deleted');
    if (!items.length) {
        list.innerHTML = '<div style="padding:16px;color:var(--text-muted);font-size:12px;">本会话还没有素材。对话中的图片、文档、生成结果会自动出现在这里。</div>';
        return;
    }
    controls.mount(list, items.map(m => {
        const url = m.file_url || m.public_url || '';
        const isImg = (m.mime || '').startsWith('image/');
        const open = () => openSessionMaterial(m.id);
        const thumb = isImg && url
            ? `<img class="sm-thumb" src="${escapeHtml(url)}" alt="" ${controls.click(open)}>`
            : `<div class="sm-thumb" style="display:flex;align-items:center;justify-content:center;" ${controls.click(open)}>📄</div>`;
        const pinLabel = m.status === 'pinned' ? '取消钉住' : '钉住';
        const status = m.status === 'promoted' ? '已提升' : (m.status === 'pinned' ? '已钉住' : '草稿');
        return `<div class="sm-item">
            ${thumb}
            <div class="sm-meta">
                <div class="sm-name" title="${escapeHtml(m.name || '')}" ${controls.click(open)}>${escapeHtml(m.name || '')}</div>
                <div class="sm-sub">${escapeHtml(m.origin || '')} · ${status}</div>
            </div>
            <div class="sm-actions">
                <button class="btn btn-xs" ${controls.click(() => pinSessionMaterial(m.id, m.status !== 'pinned'))}>${pinLabel}</button>
                ${projectState.currentProjectId ? `<button class="btn btn-xs" ${controls.click(() => promoteSessionMaterial(m.id,'art'))}>入库</button>` : `<button class="btn btn-xs" ${controls.click(() => promoteSessionMaterial(m.id,'art','global'))}>入全局库</button>`}
                ${(m.mime || '').startsWith('text/') || (m.name || '').endsWith('.md')
                    ? `<button class="btn btn-xs" ${controls.click(() => promoteSessionMaterial(m.id,'knowledge'))}>知识</button>` : ''}
            </div>
        </div>`;
    }).join(''));
}

async function pinSessionMaterial(id, pinned) {
    const sid = projectState.currentChatSessionId;
    if (!sid || !id) return;
    try {
        await api(`${_sessionApiBase()}/sessions/${sid}/materials/${id}/pin`, {
            method: 'POST', body: { pinned: !!pinned },
        });
        await refreshSessionMaterials();
    } catch (e) {
        showToast('钉住失败: ' + (e.message || e), 'error');
    }
}

async function promoteSessionMaterial(id, sink, scope) {
    const sid = projectState.currentChatSessionId;
    if (!sid || !id) return;
    try {
        await api(`${_sessionApiBase()}/sessions/${sid}/materials/${id}/promote`, {
            method: 'POST', body: { sink, scope: scope || 'project' },
        });
        showToast('已提升', 'success');
        await refreshSessionMaterials();
    } catch (e) {
        showToast('提升失败: ' + (e.message || e), 'error');
    }
}

function _sessionMaterialPickerHtml() {
    const items = _sessionMaterialsCache.filter(m => m.status !== 'deleted');
    if (!items.length) return '';
    return `<div class="sm-picker">
        <div class="sm-picker-title">附带本会话素材</div>
        ${items.map(m => {
            const checked = m.status === 'pinned' || m.origin === 'upload';
            return `<label><input type="checkbox" data-sm-id="${escapeHtml(m.id)}" ${checked ? 'checked' : ''}>
                <span>${escapeHtml(m.name || m.id)}</span>
                <span style="color:var(--text-muted);font-size:11px;">${escapeHtml(m.origin || '')}</span>
            </label>`;
        }).join('')}
    </div>`;
}

function _selectedMaterialIds(card) {
    if (!card) return [];
    return [...card.querySelectorAll('.sm-picker input[data-sm-id]:checked')].map(el => el.dataset.smId).filter(Boolean);
}

async function openSessionMaterial(id) {
    const m = (_sessionMaterialsCache || []).find(x => x.id === id);
    if (!m) return;
    const url = m.file_url || m.public_url || '';
    if ((m.mime || '').startsWith('image/')) {
        if (url) window.open(url, '_blank');
        return;
    }
    if (!url) {
        showToast('这份素材没有可打开的文件', 'warning');
        return;
    }
    try {
        const resp = await requestRaw(url);
        if (!resp.ok) throw new Error(resp.statusText);
        const text = await resp.text();
        if (typeof _previewAttachedDocText === 'function') {
            _previewAttachedDocText(m.name || '素材', text);
        } else {
            showToast(m.name || '已打开', 'info');
        }
    } catch (e) {
        showToast('打不开这份素材', 'warning');
    }
}

async function collectBubbleImage(url) {
    const sid = projectState.currentChatSessionId;
    if (!sid || !url) return;
    try {
        await api(`${_sessionApiBase()}/sessions/${sid}/materials/attach-urls`, {
            method: 'POST', body: { urls: [url], origin: 'upload' },
        });
        await refreshSessionMaterials();
        showToast('已收入本会话素材', 'success');
    } catch (e) {
        showToast('收进素材箱失败: ' + (e.message || e), 'error');
    }
}

async function loadMemoryPanel(query = '', typeFilter = null) {
    const controls = createRenderActions();
    if (typeFilter !== null) _memoryFilter = typeFilter;
    const list = document.getElementById('memoryPanelList');
    if (!list) return;

    // 更新过滤按钮高亮
    ['all','user_profile','behavior_feedback','project_context','external_ref'].forEach(t => {
        const btn = document.getElementById('memFilter' + {
            all:'All', user_profile:'User', behavior_feedback:'Feedback',
            project_context:'Project', external_ref:'External'
        }[t]);
        if (btn) btn.style.background = (t === _memoryFilter) ? 'var(--primary)' : '';
        if (btn) btn.style.color = (t === _memoryFilter) ? 'var(--ads-c-fff)' : '';
    });

    list.innerHTML = '<div style="padding:12px;color:var(--text-muted);font-size:12px;">加载中…</div>';
    try {
        const pid = projectState.currentProjectId || '__global__';
        let url = `/projects/${pid}/memory?limit=50`;
        if (query) url += `&query=${encodeURIComponent(query)}`;
        if (_memoryFilter && _memoryFilter !== 'all') url += `&type=${_memoryFilter}`;
        const data = await api(url);
        const items = data.memories || [];
        if (!items.length) {
            list.innerHTML = '<div style="padding:16px;color:var(--text-muted);font-size:12px;text-align:center;">暂无记忆</div>';
            return;
        }
        const _TYPE_ICONS = {
            user_profile:'👤', behavior_feedback:'💬',
            project_context:'📁', external_ref:'🔗',
            user:'👤', project:'📁', technical:'📁',
            decision:'📁', handoff:'📁', insight:'💬', project_status:'📁'
        };
        const _SRC_LABEL = { ads: 'ADS', codebuddy: 'CodeBuddy', claude: 'Claude' };
        controls.mount(list, items.map(m => {
            const icon = _TYPE_ICONS[m.type] || '📝';
            const date = (m.created_at || '').slice(0, 10);
            const src = m.source || 'ads';
            const srcLabel = _SRC_LABEL[src] || src;
            const readonly = !!m.readonly || String(m.id || '').startsWith('cli:');
            const delBtn = readonly
                ? `<span class="memory-date" title="${escHtml(m.source_path || '')}" style="opacity:.7;">只读</span>`
                : `<button class="btn-icon memory-del-btn" ${controls.click(() => deleteMemory(m.id))} title="删除">🗑</button>`;
            return `<div class="memory-item">
                <div class="memory-item-header">
                    <span class="memory-type-badge">${icon} ${escHtml(m.type)}</span>
                    <span class="memory-type-badge" style="opacity:.75;">${escHtml(srcLabel)}</span>
                    <span class="memory-date">${date}</span>
                    ${delBtn}
                </div>
                <div class="memory-title">${escHtml(m.title)}</div>
                ${m.content ? `<div class="memory-content">${escHtml(m.content.slice(0, 200))}${m.content.length > 200 ? '…' : ''}</div>` : ''}
            </div>`;
        }).join(''));
    } catch(e) {
        list.innerHTML = `<div style="padding:12px;color:var(--warning);font-size:12px;">加载失败: ${escHtml(String(e))}</div>`;
    }
}

async function deleteMemory(memId) {
    if (!confirm('确认删除这条记忆？')) return;
    try {
        const pid = projectState.currentProjectId || '__global__';
        await originalApi(`/projects/${pid}/memory/${memId}`, { method: 'DELETE' });
        await loadMemoryPanel(document.getElementById('memorySearchInput')?.value || '', _memoryFilter);
        showToast('记忆已删除', 'success');
    } catch(e) {
        showToast('删除失败: ' + e, 'error');
    }
}

/** 加载并渲染历史会话列表 */
/** session title 显示文字（过滤掉 session-id 格式的 title，回退到日期） */
function _sessionDisplayTitle(s) {
    const t = s.title || '';
    // session id、默认「新对话」、磁盘路径都不进标题栏：路径会看起来像当前工作区
    if (!t || t.startsWith('sess-') || /^[0-9a-f\-]{8,}$/i.test(t) || t === '新对话' || _looksLikeFsPath(t)) {
        const d = s.updated_at || s.created_at || '';
        const cnt = s.message_count || 0;
        return cnt > 0 ? `对话（${d.slice(0,10)}，${cnt}条）` : `新对话（${d.slice(0,10)}）`;
    }
    return t;
}

// 会话标题缓存：id → session 对象（loadChatSessions 刷新；聊天面板头部小字展示用）
const _chatSessionTitles = {};

/** 聊天面板头部：在「AI 助手 · 项目名」旁以小字显示当前会话标题（历史记录同款显示文字） */
async function _updateChatPanelSessionTitle(sessionId, force) {
    const el = document.getElementById('chatPanelSessionTitle');
    if (!el) return;
    if (!sessionId) { el.textContent = ''; el.style.display = 'none'; return; }
    const tok = _chatLoadStart();
    let s = force ? null : _chatSessionTitles[sessionId];
    if (!s) {
        try {
            const data = await api(`${_sessionApiBase()}/sessions?limit=50`);
            if (_chatLoadStale(tok)) return;
            for (const it of (data.sessions || [])) _chatSessionTitles[it.id] = it;
            s = _chatSessionTitles[sessionId];
        } catch (e) { /* 静默：拿不到标题就不显示 */ }
    }
    if (_chatLoadStale(tok) || sessionId !== projectState.currentChatSessionId) return;
    if (s && (s.message_count || 0) > 0) {
        el.textContent = _sessionDisplayTitle(s);
        el.title = el.textContent;
        el.style.display = '';
    } else {
        // 空会话不显示（新建对话时保持干净；首条消息发出后 finally 里会强制刷新）
        el.textContent = '';
        el.title = '';
        el.style.display = 'none';
    }
}

async function loadChatSessions() {
    const tok = _chatLoadStart();
    const controls = createRenderActions();
    const listEl = document.getElementById('chatHistoryList');
    if (!listEl) return;
    listEl.innerHTML = '<div style="padding:12px;color:var(--text-muted);font-size:12px;">加载中...</div>';
    try {
        const data = await api(`${_sessionApiBase()}/sessions`);
        if (_chatLoadStale(tok)) return;
        // 过滤掉空会话（0条消息）和群聊会话（source=group，属于群聊 Tab）
        const sessions = (data.sessions || []).filter(s => (s.message_count || 0) > 0 && s.source !== 'group');
        // 顺带刷新标题缓存（聊天面板头部小字用；含 0 条消息的会话也缓存）
        for (const s of (data.sessions || [])) _chatSessionTitles[s.id] = s;
        if (!sessions.length) {
            listEl.innerHTML = '<div style="padding:12px;color:var(--text-muted);font-size:12px;">暂无历史对话</div>';
            return;
        }
        // 按日期分组
        const groups = { '今天': [], '本周': [], '更早': [] };
        const now = new Date();
        const todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate());
        const weekStart = new Date(todayStart); weekStart.setDate(todayStart.getDate() - 7);
        for (const s of sessions) {
            const d = new Date(s.updated_at || s.created_at);
            if (d >= todayStart) groups['今天'].push(s);
            else if (d >= weekStart) groups['本周'].push(s);
            else groups['更早'].push(s);
        }
        let html = '';
        for (const [label, items] of Object.entries(groups)) {
            if (!items.length) continue;
            html += `<div class="chat-history-group">${label}</div>`;
            for (const s of items) {
                const isCurrent = s.id === projectState.currentChatSessionId;
                const active = isCurrent ? ' active' : '';
                const displayTitle = _sessionDisplayTitle(s);
                // 当前会话标签 + Running 状态
                const currentBadge = isCurrent
                    ? `<span style="font-size:10px;padding:1px 6px;border-radius:3px;
                           background:rgba(99,102,241,.15);color:var(--primary);margin-left:4px;
                           white-space:nowrap;">当前对话</span>`
                    : '';
                const runningBadge = (isCurrent && chatState.chatSending)
                    ? `<span style="font-size:10px;color:var(--ads-c-34d058);margin-left:4px;white-space:nowrap;">
                           ● Running</span>`
                    : '';
                html += `<div class="chat-history-item${active}" data-session-id="${escapeHtml(s.id)}" ${controls.click(() => switchChatSession(s.id))}>
                    <span class="hi-icon">💬</span>
                    <span class="hi-title" title="${escHtml(displayTitle)}" style="min-width:0;overflow:hidden;text-overflow:ellipsis;">${escHtml(displayTitle)}</span>
                    ${currentBadge}${runningBadge}
                    <span class="hi-meta" style="margin-left:auto;">${s.message_count || 0}条</span>
                    <button class="hi-del btn-icon" ${controls.click(event => { event.stopPropagation(); deleteChatSession(s.id); })} title="删除">✕</button>
                </div>`;
            }
        }
        controls.mount(listEl, html);
    } catch (e) {
        if (_chatLoadStale(tok)) return;
        listEl.innerHTML = '<div style="padding:12px;color:var(--text-muted);font-size:12px;">加载失败</div>';
    }
}

/** 切换到指定会话 */
async function switchChatSession(sessionId) {
    // 流式中禁止切换会话重绘，否则会吃掉进行中的用户气泡
    if (chatState.chatSending || chatState.streamAbortController) {
        console.warn('[chat] skip switchChatSession while streaming');
        return;
    }
    const container = document.getElementById('chatMessages');
    if (!container) return;
    const _tok = _chatLoadStart();
    projectState.currentChatSessionId = sessionId;
    _updateChatPanelSessionTitle(sessionId);
    refreshSessionMaterials();
    _cliClearMem();  // 切会话时清空内存任务，后台任务面板跟着切
    _persistChatWorkspace();
    // 关闭历史面板，让消息区可见
    const panel = document.getElementById('chatHistoryPanel');
    if (panel) panel.style.display = 'none';
    container.innerHTML = '';
    try {
        const data = await api(`${_sessionApiBase()}/sessions/${sessionId}/messages`);
        const messages = data.messages || [];
        // 迟到的响应不许往新 context 的面板里铺内容
        if (_chatLoadStale(_tok) || sessionId !== projectState.currentChatSessionId || chatState.chatSending) return;
        chatState.chatHistory = messages.map(m => ({ role: m.role, content: m.content }));
        container.replaceChildren();
        if (!messages.length) { showChatWelcome(); return; }
        _markChatRendered(_tok);
        for (const msg of messages) {
            let actionObj = null;
            if (msg.action_data) {
                try { actionObj = typeof msg.action_data === 'string' ? JSON.parse(msg.action_data) : msg.action_data; }
                catch { actionObj = null; }
            }
            if (actionObj) {
                actionObj._message_id = msg.id;
                actionObj._state = msg.action_state || 'pending';
                actionObj._result = msg.action_result || null;
            }
            if (actionObj && actionObj.type === 'group_agent_reply') {
                const _ag2 = actionObj.agent || '', _em2 = actionObj.emoji || '🤖', _co2 = actionObj.color || '#888';
                appendChatBubble(msg.role, msg.content, msg.created_at, null, msg.images || [], [], msg.thinking || [], container, _msgLlmMeta(msg));
                const _me2 = container.lastElementChild;
                if (_me2) {
                    const _av2 = _me2.querySelector('.chat-avatar-wrap, .chat-msg-avatar');
                    if (_av2) { _av2.className='chat-msg-avatar group-agent-avatar'; _av2.style.cssText=`background:${_co2}20;border:1.5px solid ${_co2}40;color:${_co2};font-size:16px;width:28px;height:28px;border-radius:50%;display:flex;align-items:center;justify-content:center;flex-shrink:0;margin-top:2px;`; _av2.textContent=_em2; }
                    const _ct2 = _me2.querySelector('.chat-msg-content');
                    if (_ct2 && !_ct2.querySelector('.group-agent-name')) { const _nd2=document.createElement('div'); _nd2.className='group-agent-name'; _nd2.style.cssText=`color:${_co2};font-size:11px;font-weight:600;margin-bottom:3px;margin-left:2px;`; _nd2.textContent=_ag2; _ct2.insertBefore(_nd2,_ct2.firstChild); }
                    const _bb2 = _me2.querySelector('.chat-msg-bubble'); if (_bb2) _bb2.style.borderLeft=`3px solid ${_co2}40`;
                    _me2.classList.add('group-agent-msg');
                }
            } else {
            appendChatBubble(msg.role, msg.content, msg.created_at, actionObj, msg.images || [], [], msg.thinking || [], container, _msgLlmMeta(msg));
            }
        }
        scrollChatToBottom({ settle: true });
    } catch (e) {
        console.warn('[session] 切换会话失败', e);
        if (!_chatLoadStale(_tok) && sessionId === projectState.currentChatSessionId && !chatState.chatSending && !_loadGlobalChatFromStorage(sessionId)) showChatWelcome();
    }
    // 若后台任务面板开着，刷新为当前会话的任务
    const _tp = document.getElementById('tasksSidePanel');
    if (_tp && _tp.style.display !== 'none') _refreshTasksPanel();
}

/** 删除单个会话 */
async function deleteChatSession(sessionId) {
    if (!confirm('删除此对话？')) return;
    try {
        await api(`${_sessionApiBase()}/sessions/${sessionId}`, { method: 'DELETE' });
        if (projectState.currentChatSessionId === sessionId) {
            projectState.currentChatSessionId = null;
            syncChatSessionInfo();
            chatState.chatHistory = [];
            const container = document.getElementById('chatMessages');
            if (container) container.innerHTML = '';
            showChatWelcome();
        }
        await loadChatSessions();
    } catch (e) {
        showToast('删除失败', 'error');
    }
}

/** 清空全部会话 */
async function deleteAllChatSessions() {
    if (!confirm('清空全部历史对话？此操作不可恢复。')) return;
    try {
        await api(`${_sessionApiBase()}/sessions/all`, { method: 'DELETE' });
        projectState.currentChatSessionId = null;
        syncChatSessionInfo();
        chatState.chatHistory = [];
        const container = document.getElementById('chatMessages');
        if (container) container.innerHTML = '';
        showChatWelcome();
        await loadChatSessions();
    } catch (e) {
        showToast('清空失败', 'error');
    }
}

/** 确保有当前会话，没有则自动新建 */
async function _ensureChatSession() {
    if (projectState.currentChatSessionId) return projectState.currentChatSessionId;
    const owner = chatState.activeSend;
    let id;
    try {
        const data = await api(`${_sessionApiBase()}/sessions`, { method: 'POST', body: {} });
        id = data.id;
    } catch (e) {
        id = 'default';
    }
    if (owner === chatState.activeSend) {
        projectState.currentChatSessionId = id;
        _persistChatWorkspace();
    }
    return id;
}

/**
 * 加载全局聊天历史
 */
/**
 * 流式聊天：fetch + ReadableStream，逐 token 渲染到气泡。
 * 返回与非流式路径兼容的 {reply, action, actions} 对象。
 */
   // 当前流式请求的 AbortController

function abortChatStreaming() {
    if (chatState.streamAbortController) {
        chatState.streamAbortController.abort();
        chatState.streamAbortController = null;
    }
}

async function _sendChatStreaming(url, body) {
    const startedAt = performance.now();
    const owner = chatState.activeSend;
    const ownsPanel = () => chatState.activeSend === owner;
    const controls = createRenderActions();
    // 保留 chatTyping 显示状态文字，等第一个 text_delta 再移除。
    // CLI 模式没有 round_start / thinking_delta，思考期间没有任何事件，给气泡加个已持续时长。
    const _typingEl = document.getElementById('chatTyping');
    const _typingBubble = _typingEl?.querySelector('.chat-msg-bubble');
    let _typingLabel = '正在思考…';
    let _typingTimer = null;
    let _typingStartedAt = Date.now();
    const _renderTypingText = () => {
        if (!_typingBubble) return;
        const sec = Math.max(0, Math.floor((Date.now() - _typingStartedAt) / 1000));
        const elapsed = sec >= 60 ? `${Math.floor(sec / 60)} 分 ${sec % 60} 秒` : `${sec} 秒`;
        const textEl = _typingBubble.querySelector('.chat-typing-text');
        if (textEl) textEl.textContent = `${_typingLabel} · ${elapsed}`;
    };
    const _setChatTyping = (label) => {
        _typingLabel = label;
        _typingStartedAt = Date.now();
        if (!_typingBubble) return;
        _typingBubble.innerHTML = `<span class="chat-typing-text">${label} · 0 秒</span>`;
        if (!_typingTimer) {
            _typingTimer = setInterval(() => {
                if (!_typingBubble.isConnected) { clearInterval(_typingTimer); _typingTimer = null; return; }
                _renderTypingText();
            }, 1000);
        }
    };
    const _stopChatTyping = () => {
        if (_typingTimer) { clearInterval(_typingTimer); _typingTimer = null; }
    };
    _setChatTyping('正在思考…');

    // 流式气泡先隐藏，等第一个 text_delta 才显示
    const container = document.getElementById('chatMessages');
    const bubbleWrapper = document.createElement('div');
    bubbleWrapper.className = 'chat-msg assistant _streaming';
    bubbleWrapper.style.display = 'none';
    controls.mount(bubbleWrapper, `
        ${_buildAssistantAvatar(controls)}
        <div class="chat-msg-content">
            <div class="chat-msg-bubble _stream-bubble"></div>
            <div class="chat-msg-time"></div>
        </div>`);
    container.appendChild(bubbleWrapper);

    const bubbleEl = bubbleWrapper.querySelector('._stream-bubble');

    let fullText = '';
    const generatedImages = [];
    let _savedMsgId = null;  // message_done 时收到的 DB msg_id，卡片创建后写入
    let finalAction = null;
    let finalActions = [];
    // J-3b: 分组思考面板状态
    let _stopReasonWarning = null;   // 'max_tokens' | null
    let _roundsPanel = null;          // 整体容器
    let _roundsHeader = null;         // 标题行（"思考了 N 轮 · M 步 · Xs"）
    let _curRoundEl = null;           // 当前轮次 DOM 元素
    let _curRoundBody = null;         // 当前轮次展开区
    let _curRoundThinkingEl = null;   // 当前轮次推理文本元素
    let _curRoundStepsEl = null;      // 当前轮次工具步骤容器
    let _curRoundBuf = '';            // 当前轮次推理缓冲
    let _roundCount = 0;              // 已开始的轮次数
    let _stepCount = 0;               // 总工具调用步骤数
    let _panelStartTime = 0;          // 面板开始时间（计算总耗时）
    const _roundSteps = [];           // [{tool,summary,duration_ms,args_hint}]（用于持久化）

    // 面板最后一行的实时状态：当前正在做的事 + 这一步已经持续了多久（每秒刷新，流结束即移除）
    let _liveAction = null;           // { label, startedAt }
    let _liveStatusEl = null;
    let _liveTimer = null;
    const _fmtStepElapsed = (ms) => {
        const sec = Math.max(0, Math.floor(ms / 1000));
        return sec >= 60 ? `${Math.floor(sec / 60)} 分 ${sec % 60} 秒` : `${sec} 秒`;
    };
    const _renderLiveStatus = () => {
        if (!_roundsPanel || !_liveAction) return;
        if (!_liveStatusEl) _liveStatusEl = document.createElement('div');
        _liveStatusEl.className = 'crp-live-status';
        _liveStatusEl.textContent = `⟳ ${_liveAction.label} · ${_fmtStepElapsed(Date.now() - _liveAction.startedAt)}`;
        // 始终贴在面板最后：工具步骤和「已停止」提示会插到它前面
        if (_liveStatusEl.parentNode !== _roundsPanel || _roundsPanel.lastElementChild !== _liveStatusEl) {
            _roundsPanel.appendChild(_liveStatusEl);
        }
    };
    const _setLiveAction = (label) => {
        if (!_roundsPanel || !label) return;
        // 同一件事持续期间沿用最初的开始时间；换了事才重新计时
        if (!_liveAction || _liveAction.label !== label) _liveAction = { label, startedAt: Date.now() };
        _renderLiveStatus();
        if (!_liveTimer) _liveTimer = setInterval(() => { _roundsPanel ? _renderLiveStatus() : _stopLiveStatus(); }, 1000);
    };
    const _stopLiveStatus = () => {
        if (_liveTimer) { clearInterval(_liveTimer); _liveTimer = null; }
        _liveAction = null;
        _liveStatusEl?.remove();
        _liveStatusEl = null;
    };

    // 收尾思考面板：标记运行中轮次/步骤为完成、移除空轮次。
    // 错误分支和流异常都提前 return / 走 fallback，不会经过流结束清理，必须手动调用
    const _finalizeRoundsPanel = (suffix) => {
        _stopChatTyping();
        if (!_roundsPanel) return;
        _stopLiveStatus();
        if (_curRoundEl) {
            const _hasContent = (_curRoundBuf || '').trim().length > 0
                || ((_curRoundBody && _curRoundBody.children.length) || 0) > 0;
            if (!_hasContent) _curRoundEl.remove();   // 空轮次（如轮首被掐断）直接移除
        }
        _roundsPanel.querySelectorAll('.crp-round-running').forEach(el => {
            el.classList.remove('crp-round-running');
            el.classList.add('crp-round-done');
        });
        settleUnconfirmedTools(_roundsPanel);
        if (_roundsHeader && suffix) _roundsHeader.textContent += suffix;
        setTracePanelOpen(_roundsPanel, false);
    };

    // 节流 Markdown 渲染：每 300ms 或每 200 字渲染一次，减少闪烁
    let _lastRenderLen = 0;
    let _renderTimer = null;
    const _scheduleRender = () => {
        if (_renderTimer) return;
        _renderTimer = setTimeout(() => {
            _renderTimer = null;
            if (!ownsPanel()) return;
            if (fullText.length - _lastRenderLen > 10) {
                controls.mount(bubbleEl, formatChatContent(controls, fullText));
                _lastRenderLen = fullText.length;
                scrollChatToBottom();
            }
        }, 300);
    };

    const controller = new AbortController();
    chatState.streamAbortController = controller;
    try {
        body.chat_session_id = await _ensureChatSession();
        const fetchResp = await requestRaw(`${API}${url}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
            signal: controller.signal,
        });

        if (!fetchResp.ok || !fetchResp.body) {
            if (!ownsPanel()) return;
            // fallback 到非流式
            bubbleWrapper.remove();
            return await originalApi(url.replace('/stream', ''), {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body),
            });
        }

        const reader = fetchResp.body.getReader();
        const decoder = new TextDecoder();
        let buf = '';
        let eventName = '';

        while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            if (!ownsPanel()) continue;  // 原请求继续读完，不向新项目的面板分发事件

            buf += decoder.decode(value, { stream: true });
            const lines = buf.split('\n');
            buf = lines.pop(); // 未完成的行留在 buf

            for (const line of lines) {
                if (line.startsWith('event: ')) {
                    eventName = line.slice(7).trim();
                    continue;
                }
                if (!line.startsWith('data: ')) continue;

                let data;
                try { data = JSON.parse(line.slice(6)); } catch { continue; }

                if (eventName === 'turn_begin') {
                    // 后端已经给了本轮的 turn_id，换掉前端临时生成的 sess_<ts>，
                    // 任务面板的分组 key 才和库里的 turn_id 是同一个值。
                    _cliSessionAdoptTurnId(data.turn_id);

                } else if (eventName === 'text_delta') {
                    _setLiveAction('正在生成答复');
                    // 第一个 text_delta：移除 chatTyping，显示流式气泡
                    if (bubbleWrapper.style.display === 'none') {
                        document.getElementById('chatTyping')?.remove();
                        bubbleWrapper.style.display = '';
                    }                    fullText += data.delta;
                    // 每 200 字或 300ms 做一次 Markdown 渲染
                    if (fullText.length - _lastRenderLen >= 200) {
                        if (_renderTimer) { clearTimeout(_renderTimer); _renderTimer = null; }
                        controls.mount(bubbleEl, formatChatContent(controls, fullText));
                        _lastRenderLen = fullText.length;
                        scrollChatToBottom();
                    } else {
                        _scheduleRender();
                    }

                } else if (eventName === 'agent_info') {
                    // @mention：流式气泡改为 Agent 样式（emoji 头像 + 主题色 + 名称行）
                    const c = data.color || '#888';
                    const avatarEl = bubbleWrapper.querySelector('.chat-avatar-wrap, .chat-msg-avatar');
                    if (avatarEl) {
                        avatarEl.className = 'chat-msg-avatar group-agent-avatar';
                        avatarEl.style.cssText = `background:${c}20;border:1.5px solid ${c}40;color:${c};font-size:16px;width:28px;height:28px;border-radius:50%;display:flex;align-items:center;justify-content:center;flex-shrink:0;margin-top:2px;`;
                        avatarEl.textContent = data.emoji || '';
                    }
                    const contentEl = bubbleWrapper.querySelector('.chat-msg-content');
                    if (contentEl && !contentEl.querySelector('.group-agent-name')) {
                        const nameDiv = document.createElement('div');
                        nameDiv.className = 'group-agent-name';
                        nameDiv.style.cssText = `color:${c};font-size:11px;font-weight:600;margin-bottom:3px;margin-left:2px;`;
                        nameDiv.textContent = data.agent || '';
                        contentEl.insertBefore(nameDiv, contentEl.firstChild);
                    }
                    if (bubbleEl) bubbleEl.style.borderLeft = `3px solid ${c}40`;
                    bubbleWrapper.classList.add('group-agent-msg');

                } else if (eventName === 'mcp_status') {
                    // MCP 连接进度条
                    let mcpBar = document.getElementById('mcpStatusBar');
                    if (!mcpBar) {
                        mcpBar = document.createElement('div');
                        mcpBar.id = 'mcpStatusBar';
                        mcpBar.style.cssText = 'margin:0 0 6px 36px;font-size:11px;display:flex;align-items:center;gap:6px;flex-wrap:wrap;padding:4px 10px;border-left:2px solid rgba(163,113,247,0.4);border-radius:0 4px 4px 0;';
                        container.insertBefore(mcpBar, bubbleWrapper);
                    }
                    const conn = (data.connecting || []);
                    const ready = (data.ready || []);
                    const failed = (data.failed || []);
                    let tags = '';
                    conn.forEach(n  => { tags += `<span style="color:var(--text-muted);opacity:.7">⏳ ${escapeHtml(n)}</span>`; });
                    ready.forEach(n => { tags += `<span style="color:var(--ads-c-3fb950)">✓ ${escapeHtml(n)}</span>`; });
                    failed.forEach(n=> { tags += `<span style="color:var(--text-muted);opacity:.5;text-decoration:line-through">${escapeHtml(n)}</span>`; });
                    const label = conn.length > 0 ? '🔌 MCP 连接中…' : '🔌 MCP';
                    mcpBar.innerHTML = `<span style="color:rgba(163,113,247,0.8);font-weight:600;">${label}</span>${tags}`;
                    // 全部完成（无 connecting）时淡出
                    if (conn.length === 0) {
                        setTimeout(() => { if (mcpBar) mcpBar.style.opacity = '0.4'; }, 1500);
                    }

                } else if (eventName === 'context_memory') {
                    // 在思考面板之前插入记忆注入提示
                    if (data.count > 0 && !document.getElementById('ctxMemoryHint')) {
                        const hint = document.createElement('div');
                        hint.id = 'ctxMemoryHint';
                        hint.className = 'ctx-memory-hint';
                        const titles = (data.memories || []).map(m => m.title).join('、');
                        controls.mount(hint, `
                            <span class="ctx-mem-icon">🧠</span>
                            <span class="ctx-mem-text">已注入 <b>${data.count}</b> 条记忆</span>
                            <span class="ctx-mem-toggle" ${controls.click((_event, node) => node.parentElement.classList.toggle('ctx-mem-expanded'))}>›</span>
                            <div class="ctx-mem-detail">${escHtml(titles)}</div>`);
                        container.insertBefore(hint, bubbleWrapper);
                    }

            } else if (eventName === 'round_start') {
                    // J-3b: 新一轮开始 — 创建整体面板（首轮）或新轮次组（后续轮）
                    _roundCount++;
                    if (!_roundsPanel) {
                        _panelStartTime = Date.now();
                        document.getElementById('chatTyping')?.remove();
                        _roundsPanel = document.createElement('div');
                        _roundsPanel.className = 'crp-rounds-panel';
                        controls.mount(_roundsPanel, `
                            ${tracePanelHeader(controls, '思考中…', true)}
                            <div class="crp-rounds-body"></div>`);
                        container.insertBefore(_roundsPanel, bubbleWrapper);
                        _roundsHeader = _roundsPanel.querySelector('.crp-rounds-title');
                    }
                    if (_roundsHeader) _roundsHeader.textContent = `思考中… · ${_roundCount} 轮 · ${_stepCount} 步`;
                    _setLiveAction('思考中');
                    // 结束上一轮（标记为完成）
                    if (_curRoundEl) {
                        _curRoundEl.classList.remove('crp-round-running');
                        _curRoundEl.classList.add('crp-round-done');
                        if (_curRoundThinkingEl && _curRoundBuf) {
                            _curRoundThinkingEl.textContent = _curRoundBuf;
                        }
                    }
                    // 创建新轮次 DOM
                    _curRoundBuf = '';
                    const roundsBody = _roundsPanel.querySelector('.crp-rounds-body');
                    _curRoundEl = document.createElement('div');
                    _curRoundEl.className = 'crp-round-group crp-round-running';
                    _curRoundEl.dataset.round = data.round;
                    controls.mount(_curRoundEl, `
                        ${traceRoundHeader(controls, Number(data.round) || _roundCount, { placeholder: true })}
                        <div class="crp-round-body"></div>`);
                    roundsBody.appendChild(_curRoundEl);
                    _curRoundBody = _curRoundEl.querySelector('.crp-round-body');
                    // 穿插模式：thinking 和 tool 都直接追加到 body，不再用固定容器
                    _curRoundThinkingEl = null;   // 当前活跃的 thinking 块
                    _curRoundStepsEl = _curRoundBody; // tool 步骤直接加到 body
                    scrollChatToBottom();

                } else if (eventName === 'thinking_delta') {
                    _setLiveAction('思考中');
                    _curRoundBuf += data.delta || '';
                    // 穿插模式：没有活跃 thinking 块时新建一个（tool 后面继续思考时插入新块）
                    if (!_curRoundThinkingEl && _curRoundBody) {
                        _curRoundThinkingEl = document.createElement('div');
                        _curRoundThinkingEl.className = 'crp-round-thinking';
                        _curRoundBody.appendChild(_curRoundThinkingEl);
                    }
                    if (_curRoundThinkingEl) {
                        if (window.marked) {
                            try { _curRoundThinkingEl.innerHTML = marked.parse(_curRoundBuf); }
                            catch(e) { _curRoundThinkingEl.textContent = _curRoundBuf; }
                        } else {
                            _curRoundThinkingEl.textContent = _curRoundBuf;
                        }
                    }
                    const _reasoningEl = _curRoundEl?.querySelector('.crp-round-reasoning');
                    if (_reasoningEl) {
                        const _snippet = _curRoundBuf.replace(/\n+/g, ' ').slice(0, 120);
                        _reasoningEl.textContent = _curRoundBuf.length > 120 ? _snippet + '…' : _snippet;
                        _reasoningEl.classList.remove('crp-reasoning-hidden', 'crp-round-reasoning-placeholder');
                    }
                    scrollChatToBottom();

                } else if (eventName === 'thinking_done') {
                    // J-3b: 当前轮推理完成
                    const fullText_ = data.text || _curRoundBuf;
                    // 摘要行截断
                    const _reasoningEl = _curRoundEl?.querySelector('.crp-round-reasoning');
                    if (_reasoningEl && fullText_) {
                        const _snippet = fullText_.replace(/\n+/g, ' ').slice(0, 120);
                        _reasoningEl.textContent = fullText_.length > 120 ? _snippet + '…' : _snippet;
                        _reasoningEl.classList.remove('crp-reasoning-hidden', 'crp-round-reasoning-placeholder');
                    }
                    if (_curRoundThinkingEl && fullText_) {
                        if (window.marked) {
                            try { _curRoundThinkingEl.innerHTML = marked.parse(fullText_); }
                            catch(e) { _curRoundThinkingEl.textContent = fullText_; }
                        } else {
                            _curRoundThinkingEl.textContent = fullText_;
                        }
                        setTraceRoundOpen(_curRoundEl, true);
                    }
                    _curRoundBuf = '';
                    _curRoundThinkingEl = null;  // 下一段思考或 tool 前重置，保证穿插顺序

                } else if (eventName === 'tool_start') {
                    if (_typingBubble) _setChatTyping('正在调用工具…');
                    const _hint = _extractArgsHint(data.tool, data.input || {});
                    const toolLabel = _TOOL_LABELS[data.tool] || `🔧 ${data.tool}`;
                    _curRoundThinkingEl = null;  // tool 插入后，后续 thinking_delta 新建块

                    // 检测生图命令：Bash 且命令包含 generate_image.py 或 lightai-skill
                    const _cmdStr = JSON.stringify(data.input || '');
                    const _isGenImg = (data.tool === 'Bash' || data.tool === 'bash') &&
                        (_cmdStr.includes('generate_image') || _cmdStr.includes('lightai-skill') || _cmdStr.includes('lightai_skill'));
                    if (_isGenImg && data.task_id) {
                        // 在聊天流气泡里插入生图转圈占位卡
                        const _spinId = `genimg_spin_${data.task_id}`;
                        if (!document.getElementById(_spinId)) {
                            const _spinEl = document.createElement('div');
                            _spinEl.id = _spinId;
                            _spinEl.className = 'chat-genimg-spinner';
                            _spinEl.dataset.reqId = data.task_id;
                            _spinEl.style.cssText = 'display:flex;align-items:center;gap:8px;padding:10px 14px;background:var(--bg-secondary);border-radius:8px;margin:6px 0;border:1px solid var(--border);';
                            _spinEl.innerHTML = `
                                <div style="width:20px;height:20px;border:2px solid var(--primary);border-top-color:transparent;border-radius:50%;animation:spin 0.8s linear infinite;flex-shrink:0;"></div>
                                <span style="font-size:13px;color:var(--text-muted);">🖼️ 生图中…（通常需要 30–60 秒）</span>
                            `;
                            bubbleEl?.appendChild(_spinEl);
                            scrollChatToBottom();
                        }
                    }
                    const _reasoningEl2 = _curRoundEl?.querySelector('.crp-round-reasoning');
                    if (_reasoningEl2 && _reasoningEl2.classList.contains('crp-reasoning-hidden')) {
                        _reasoningEl2.textContent = toolLabel;
                        _reasoningEl2.classList.remove('crp-reasoning-hidden');
                        _reasoningEl2.classList.add('crp-round-reasoning-placeholder');
                    }
                    if (_curRoundStepsEl) {
                        const taskId  = data.task_id || '';
                        // 序号：取当前对话组内的位置（与后台任务面板 # 编号对应）
                        const stepNum = taskId ? (() => {
                            const curKey = chatState.cliCurrentSession?.key || '';
                            const sessionTasks = Object.values(_CLI_TASKS_MEM)
                                .filter(t => (t.session_key || '') === curKey)
                                .sort((a,b) => (a.created_at||'').localeCompare(b.created_at||''));
                            const idx = sessionTasks.findIndex(t => t.id === taskId);
                            return idx >= 0 ? idx + 1 : (_curRoundStepsEl.querySelectorAll('.ctp-step').length + 1);
                        })() : (_curRoundStepsEl.querySelectorAll('.ctp-step').length + 1);
                        const jumpBtn = taskId
                            ? `<span class="ctp-step-jump" title="跳转到后台任务 #${stepNum}" ${controls.click(event => { event.stopPropagation(); _jumpToCliTask(taskId); })}>↗</span>`
                            : '';
                        const stepEl = document.createElement('div');
                        stepEl.className = 'ctp-step ctp-step-running';
                        stepEl.dataset.tool = data.tool;
                        if (taskId) stepEl.dataset.taskId = taskId;
                        controls.mount(stepEl, `
                            <div class="ctp-step-row1">
                                <span class="ctp-step-seq">${stepNum}</span>
                                <span class="ctp-step-dot"></span>
                                <span class="ctp-step-label">${escHtml(toolLabel)}</span>
                                <span class="ctp-step-status">…</span>
                                ${toolResultToggle(controls, true)}
                                ${jumpBtn}
                            </div>
                            ${_hint ? `<div class="ctp-step-row2">${escHtml(_hint)}</div>` : ''}
                            <div class="ctp-step-result"></div>`);
                        decorateToolStep(stepEl, data.tool, data.input);
                        appendToolStep(_curRoundStepsEl, stepEl);
                        _stepCount++;
                        if (_roundsHeader) _roundsHeader.textContent = `${_roundCount} 轮 · ${_stepCount} 步`;
                        setTraceRoundOpen(_curRoundEl, true);
                        // 实时状态行用步骤行的显示名；没归类的通用工具显示「调用工具」
                        const _liveLabel = stepEl.querySelector('.ctp-step-label')?.textContent || '';
                        _setLiveAction(/^(?:🔧 )/.test(_liveLabel) ? '调用工具' : _liveLabel);
                    }
                    // CLI 工具：注册后台任务并显示聊天框上方 Task 图标
                    if (data.task_id) {
                        _cliTaskRegister(data.task_id, toolLabel, data.tool, 'running', data.input || {});
                    }

                } else if (eventName === 'tool_done' || eventName === 'tool_error') {
                    // J-3b: 工具完成 — 更新步骤状态
                    const _dur = data.duration_ms || 0;
                    const runningSteps = [...(_roundsPanel?.querySelectorAll('.ctp-step-running') || [])];
                    const stepEl = data.task_id
                        ? runningSteps.find(el => el.dataset.taskId === data.task_id)
                        : runningSteps.find(el => el.dataset.tool === data.tool);
                    const _doneTaskId = data.task_id || stepEl?.dataset.taskId || '';
                    const failed = eventName === 'tool_error' || toolFailed(data);
                    if (!failed) generatedImages.push(...generatedToolImages(data));
                    _roundSteps.push({ tool: data.tool, summary: data.summary || '',
                                       duration_ms: _dur, args_hint: data.args_hint || '',
                                       task_id: _doneTaskId, success: !failed });
                    if (stepEl) {
                        stepEl.classList.replace('ctp-step-running', failed ? 'ctp-step-error' : 'ctp-step-done');
                        const st = stepEl.querySelector('.ctp-step-status');
                        if (st) {
                            const dur = _dur > 0 ? ` (${_dur}ms)` : '';
                            st.textContent = `${failed ? '✗' : '✓'} ${(data.summary || data.error || '').slice(0, 80)}${dur}`;
                        }
                        const resultEl = stepEl.querySelector('.ctp-step-result');
                        const toggleEl = stepEl.querySelector('.ctp-result-toggle');
                        const result = data.result || data.error;
                        if (resultEl && result) {
                            controls.mount(resultEl, _formatToolResult(controls, data.tool, result));
                            if (toggleEl) toggleEl.style.display = '';
                            if (stepEl.dataset.activityKind === 'command') {
                                const full = document.createElement('button');
                                full.type = 'button';
                                full.className = 'btn-icon ctp-full-btn';
                                full.title = '全屏查看输出';
                                full.textContent = '⛶';
                                full.onclick = () => showToolOutputModal(result, data.tool);
                                stepEl.querySelector('.ctp-step-row1')?.appendChild(full);
                            }
                        }
                        refreshActivityGroup(stepEl.closest('.chat-activity-group'));
                    }
                    // 工具结束后模型接着思考，从这一刻重新计时
                    _setLiveAction('思考中');
                    if (_typingBubble) _setChatTyping('正在生成答案…');
                    // CLI 工具：更新 /tasks 面板任务状态
                    if (_doneTaskId) {
                        _cliTaskUpdate(_doneTaskId, failed ? 'error' : 'success', data.result || data.error || '', data.duration_ms || 0);
                    }

                } else if (eventName === 'aicr_feedback') {
                    // AutoAICR 反馈：在思考面板末尾追加折叠提示
                    if (_curRoundStepsEl && (data.issues?.length || data.suggestions?.length)) {
                        const aEl = document.createElement('div');
                        aEl.className = 'ctp-step ctp-step-done ctp-aicr-hint';
                        const issueCount = (data.issues || []).length;
                        const sugCount   = (data.suggestions || []).length;
                        const icon = data.passed ? '⚠' : '❌';
                        const label = issueCount > 0
                            ? `AutoAICR ${icon} ${issueCount} 项提示` + (sugCount ? ` · ${sugCount} 建议` : '')
                            : `AutoAICR 💡 ${sugCount} 建议`;
                        controls.mount(aEl, `<span class="ctp-aicr-label" ${controls.click((_event, node) => node.closest('.ctp-aicr-hint').classList.toggle('ctp-aicr-expanded'))}>${label} ›</span>
                            <div class="ctp-aicr-body">${_formatAicrIssues(data.issues, data.suggestions)}</div>`);
                        _curRoundStepsEl.appendChild(aEl);
                    }

                } else if (eventName === 'action') {
                    finalAction = data;

                } else if (eventName === 'error') {
                    bubbleEl.innerHTML = `<span style="color:var(--warning);">⚠️ ${escapeHtml(data.message)}</span>`;
                    bubbleWrapper.style.display = '';
                    bubbleWrapper.classList.remove('_streaming');
                    _finalizeRoundsPanel(' · 已中断');
                    document.getElementById('chatTyping')?.remove();
                    _chatThinkingFinish();
                    // _streamed:true 防止外层 sendChatMessage 再 appendChatBubble 一次
                    return { reply: data.message, action: null, actions: [], _streamed: true };

                } else if (eventName === 'message_done') {
                    // 清理 MCP 状态条
                    document.getElementById('mcpStatusBar')?.remove();
                    // 检查 stop_reason：max_tokens 说明回复被截断
                    if (data.stop_reason === 'max_tokens') {
                        _stopReasonWarning = 'max_tokens';
                    }
                    // msg_id：记录下来，等卡片创建后再写入 data-message-id
                    if (data.msg_id) _savedMsgId = data.msg_id;
                    break;
                }
                eventName = '';
            }
        }

    } catch (e) {
        _stopChatTyping();
        _stopLiveStatus();
        if (!ownsPanel()) return;
        chatState.streamAbortController = null;
        // Esc 中止：显示已有内容，不 fallback
        if (e.name === 'AbortError') {
            if (_renderTimer) { clearTimeout(_renderTimer); _renderTimer = null; }
            if (fullText || generatedImages.length) {
                controls.mount(bubbleEl, formatAssistantChatContent(controls, fullText, generatedImages));
                bubbleWrapper.classList.remove('_streaming');
                bubbleWrapper.style.display = '';
                const timeEl = bubbleWrapper.querySelector('.chat-msg-time');
                if (timeEl) timeEl.textContent = formatTime(new Date().toISOString());
            } else {
                bubbleWrapper.remove();
            }
            document.getElementById('chatTyping')?.remove();
            // 在思考面板里加「已停止生成」标记，清除运行中动画
            if (_roundsPanel) {
                // 停止所有正在运行的轮次动画
                _roundsPanel.querySelectorAll('.crp-round-running').forEach(el => {
                    el.classList.remove('crp-round-running');
                    el.classList.add('crp-round-done');
                });
                settleUnconfirmedTools(_roundsPanel);
                const stopTag = document.createElement('div');
                stopTag.className = 'crp-stopped-hint';
                stopTag.textContent = '⏹ 已停止生成';
                _roundsPanel.appendChild(stopTag);
                if (_roundsHeader) _roundsHeader.textContent += ' · 已停止';
                setTracePanelOpen(_roundsPanel, true);
            }
            _chatThinkingFinish();
            scrollChatToBottom();
            return { reply: fullText, action: null, actions: [], _streamed: true, _aborted: true };
        }
        console.error('[stream] 流式请求失败:', e);
        // 流异常中断（网络断/后端重启）也要收尾思考面板，否则脉冲点一直闪
        _finalizeRoundsPanel(' · 已中断');
        document.getElementById('chatTyping')?.remove();
        // fallback 到非流式
        bubbleWrapper.remove();
        return await originalApi(url.replace('/stream', ''), { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    }

    // 流结束：实时状态行撤掉，耗时汇总改由面板标题给出
    _stopChatTyping();
    _stopLiveStatus();
    if (!ownsPanel()) return;
    chatState.streamAbortController = null;
    // 流结束：取消节流，完整 Markdown 渲染
    if (_renderTimer) { clearTimeout(_renderTimer); _renderTimer = null; }

    document.getElementById('chatTyping')?.remove();

    const _willFlushMcp = (typeof chatState.pendingMcpCards !== 'undefined' && chatState.pendingMcpCards.length > 0);
    const _actionCardHtml = finalAction ? _buildAnyActionCardHtml(controls, finalAction) : '';
    const _confirmCardInBubble = bubbleWrapper.isConnected
        ? bubbleWrapper.querySelector('.chat-confirm-project-card') : null;
    const _hasActionCard = !!(!_actionCardHtml ? false : _actionCardHtml === '__rendered__' || _actionCardHtml);
    // 无正文 + 仅有确认卡：去掉空助手气泡；但 confirm_project 已渲染进 bubble 时不能 remove 整颗 wrapper
    const _dropEmptyStreamBubble = !fullText.trim() && !generatedImages.length
        && (_willFlushMcp || (_hasActionCard && !_confirmCardInBubble))
        && !_roundsPanel;
    if (_dropEmptyStreamBubble) {
        bubbleWrapper.remove();
    } else if (!fullText.trim() && !generatedImages.length && _confirmCardInBubble) {
        bubbleWrapper.querySelector('._stream-bubble')?.remove();
        bubbleWrapper.classList.remove('_streaming');
        bubbleWrapper.style.display = '';
    } else {
        const text = fullText || (_hasActionCard || _willFlushMcp || generatedImages.length ? '' : '操作已完成。');
        controls.mount(bubbleEl, formatAssistantChatContent(controls, text, generatedImages));
        bubbleWrapper.classList.remove('_streaming');
        bubbleWrapper.style.display = '';
    }

    // J-3b: 收尾分组面板
    if (_roundsPanel) {
        settleUnconfirmedTools(_roundsPanel);
        // 最后一轮：空轮次（无推理+无工具）
        if (_curRoundEl) {
            const hasReasoning = (_curRoundBuf || '').trim().length > 0
                || _curRoundEl.querySelector('.crp-round-reasoning:not(.crp-round-reasoning-placeholder)');
            const hasSteps = (_curRoundBody?.children.length || 0) > 0;
            if (!hasReasoning && !hasSteps) {
                _curRoundEl.remove();  // 空轮次：移除轮次卡片，但保留面板（靠时间指示器）
                _roundCount = Math.max(0, _roundCount - 1);
                // 空轮次时在 body 加一行简短提示
                const _bodyEl = _roundsPanel.querySelector('.crp-rounds-body');
                if (_bodyEl && _bodyEl.children.length === 0) {
                    _bodyEl.innerHTML = `<div style="padding:4px 12px;font-size:11px;color:var(--text-muted);font-style:italic;">直接生成回复，无工具调用</div>`;
                }
            } else {
                _curRoundEl.classList.remove('crp-round-running');
                _curRoundEl.classList.add('crp-round-done');
                if (!hasSteps) setTraceRoundOpen(_curRoundEl, false);
            }
        }
        // 更新标题并折叠整体面板
        if (_roundsHeader) {
            const elapsed = _panelStartTime ? ((Date.now() - _panelStartTime) / 1000).toFixed(1) + 's' : '';
            _roundsHeader.textContent = [`${_roundCount} 轮`, `${_stepCount} 步`, elapsed].filter(Boolean).join(' · ');
        }
        // _roundsPanel 有内容（或有耗时）时才折叠显示，否则移除
        // _panelStartTime > 0 表示有真实轮次发生（纯文本回复也保留时间指示器）
        const _bodyChildren = _roundsPanel.querySelector('.crp-rounds-body')?.children.length || 0;
        if (_bodyChildren === 0 && _roundCount === 0 && _panelStartTime === 0) {
            _roundsPanel.remove();
        } else {
            setTracePanelOpen(_roundsPanel, false);
        }
        // max_tokens 截断提示：在思考面板下方插入说明
        if (_stopReasonWarning === 'max_tokens') {
            const warn = document.createElement('div');
            warn.className = 'crp-truncated-hint';
            warn.innerHTML = `⚠️ <b>回复被截断</b>（超出单次输出上限）<br>发送 <code>继续</code> 让 AI 接着执行未完成的操作`;
            _roundsPanel.insertAdjacentElement('afterend', warn);
        }
    }
    _chatThinkingFinish();

    // 追加 action 卡片（若有）；流式气泡已被移除时走独立 assistant 气泡
    if (finalAction) {
        if (bubbleWrapper.isConnected) {
            const contentEl = bubbleWrapper.querySelector('.chat-msg-content');
            const timeEl = contentEl?.querySelector('.chat-msg-time');
            if (timeEl) timeEl.textContent = formatTime(new Date().toISOString());
            bubbleWrapper.style.display = '';
            if (_actionCardHtml && _actionCardHtml !== '__rendered__' && contentEl && timeEl) {
                const card = controls.insert(contentEl, _actionCardHtml, timeEl);
                if (card && _savedMsgId && !card.dataset.messageId) card.dataset.messageId = _savedMsgId;
            }
        } else if (_actionCardHtml && _actionCardHtml !== '__rendered__') {
            // 与 MCP flush 路径一致；若已有 pending MCP 卡则留给 finally flush，避免重复
            if (!_willFlushMcp) {
                if (finalAction && _savedMsgId) finalAction._message_id = _savedMsgId;
                appendMcpActionCard(finalAction);
            }
        }
        // '__rendered__'：已由 _buildAnyActionCardHtml / _renderConfirmProjectCard 直接渲染
        if (_actionCardHtml === '__rendered__' && finalAction?.type === 'confirm_project'
            && !document.querySelector('#chatMessages .chat-confirm-project-card')) {
            _renderConfirmProjectCard(finalAction);
        }
    } else if (bubbleWrapper.isConnected) {
        const timeEl = bubbleWrapper.querySelector('.chat-msg-time');
        if (timeEl) timeEl.textContent = formatTime(new Date().toISOString());
    }
    if (bubbleWrapper.isConnected && fullText && fullText.trim() && !bubbleWrapper.querySelector('.chat-bubble-toolbar')) {
        const timeEl = bubbleWrapper.querySelector('.chat-msg-time');
        if (timeEl) controls.insert(timeEl.parentNode, _buildChatBubbleToolbarHtml(controls, projectState.currentProjectId), timeEl);
    }

    if (bubbleWrapper.isConnected && (fullText.trim() || finalAction)) {
        bubbleWrapper.dataset.turnElapsedMs = performance.now() - startedAt;
    }
    scrollChatToBottom();
    return { reply: fullText, action: finalAction, actions: finalActions,
             thinkingSteps: _roundSteps, _streamed: true };
}

async function loadChatHistory() {
    // 流式发送进行中禁止重载：会 container.innerHTML='' 冲掉刚插入的用户气泡，
    // 而 SSE/MCP 确认卡仍会往新 DOM 追加 → 表现为「只见 AI 卡、用户气泡被吃」。
    if (chatState.chatSending || chatState.streamAbortController) {
        console.warn('[chat] skip loadChatHistory while streaming');
        return;
    }
    // 起飞凭证：await 期间用户可能切了项目，回来得认得出自己已经过期
    const _tok = _chatLoadStart();
    if (!projectState.currentProjectId) {
        // 优先已记住的 session；否则取最近一条
        try {
            let sessionToLoad = projectState.currentChatSessionId;
            if (!sessionToLoad) {
                const data = await api('/chat/sessions?limit=1');
                sessionToLoad = (data.sessions || [])[0]?.id || null;
            }
            if (_chatLoadStale(_tok)) return;   // await 期间进了某个项目
            if (sessionToLoad) {
                await switchChatSession(sessionToLoad);
            } else {
                showChatWelcome();
            }
        } catch (_) {
            // fallback: localStorage
            if (_chatLoadStale(_tok)) return;
            if (!_loadGlobalChatFromStorage()) showChatWelcome();
        }
        return;
    }

    const container = document.getElementById('chatMessages');
    const base = _sessionApiBase();
    let sessionToLoad = projectState.currentChatSessionId;
    try {
        // v0.20：优先从当前 session 加载，无 session 则取最近一条（排除群聊会话）
        if (!sessionToLoad) {
            const sessData = await api(`${base}/sessions?limit=10`);
            if (_chatLoadStale(_tok) || chatState.chatSending) return;
            const latest = (sessData.sessions || []).find(s => s.source !== 'group') || null;
            sessionToLoad = latest ? latest.id : null;
            if (projectState.currentChatSessionId && projectState.currentChatSessionId !== sessionToLoad) return;
            projectState.currentChatSessionId = sessionToLoad;
            if (sessionToLoad) refreshSessionMaterials();
            _persistChatWorkspace();
        }
        let messages = [];
        if (sessionToLoad) {
            const sessResp = await api(`${base}/sessions/${sessionToLoad}/messages`);
            if (_chatLoadStale(_tok) || sessionToLoad !== projectState.currentChatSessionId || chatState.chatSending) return;
            messages = sessResp.messages || [];
        }
        _updateChatPanelSessionTitle(sessionToLoad);
        // 仅没有会话的旧项目回退到项目历史。已有的空会话保持为空。
        if (!sessionToLoad) {
            const resp = await originalApi(`${base}/history?limit=50`);
            messages = resp.messages || [];
        }

        // 迟到的响应到这里就止步：用户已经切到别的项目 / 模式了，
        // 再往 #chatMessages 里铺就是把上一个项目的对话塞进新项目的面板。
        if (_chatLoadStale(_tok) || sessionToLoad !== projectState.currentChatSessionId || chatState.chatSending) return;
        chatState.chatHistory = messages.map(m => ({ role: m.role, content: m.content }));

        if (messages.length === 0) {
            showChatWelcome();
            return;
        }

        container.innerHTML = '';
        for (const msg of messages) {
            let actionObj = null;
            if (msg.action_data) {
                try { actionObj = JSON.parse(msg.action_data); }
                catch { actionObj = null; }
            }
            // v0.19.1 action_state 注入：卡片按 _state 渲染历史已执行 / 已取消
            if (actionObj) {
                actionObj._message_id = msg.id;
                actionObj._state = msg.action_state || 'pending';
                actionObj._result = msg.action_result || null;
            }
            // group_agent_reply 或 speaker 列：还原带颜色 Agent 气泡（含思考面板）
            let _agentStyle = null;
            if (actionObj && actionObj.type === 'group_agent_reply') {
                _agentStyle = { agent: actionObj.agent || '', emoji: actionObj.emoji || '🤖', color: actionObj.color || '#888' };
            } else if (msg.speaker && msg.speaker !== 'user') {
                const _info = _AGENT_MENTIONS.find(a => a.name === msg.speaker);
                if (_info) _agentStyle = { agent: _info.name, emoji: _info.emoji, color: _info.color };
            }
            if (_agentStyle) {
                const _ag = _agentStyle.agent;
                const _em = _agentStyle.emoji;
                const _co = _agentStyle.color;
                // 用 appendChatBubble 渲染（自动处理 thinking 面板）
                appendChatBubble(msg.role, msg.content, msg.created_at, null,
                    msg.images || [], [], msg.thinking || [], container, _msgLlmMeta(msg));
                // 对最后一个子元素（文本气泡）应用 Agent 样式
                const _msgEl = container.lastElementChild;
                if (_msgEl) {
                    const _av = _msgEl.querySelector('.chat-avatar-wrap, .chat-msg-avatar');
                    if (_av) {
                        _av.className = 'chat-msg-avatar group-agent-avatar';
                        _av.style.cssText = `background:${_co}20;border:1.5px solid ${_co}40;color:${_co};font-size:16px;width:28px;height:28px;border-radius:50%;display:flex;align-items:center;justify-content:center;flex-shrink:0;margin-top:2px;cursor:pointer;`;
                        _av.textContent = _em;
                        _av.title = `${_ag} · 点击配置模型`;
                        _av.onclick = (e) => { e.stopPropagation(); showAgentLlmConfigModal(_ag); };
                    }
                    const _ct = _msgEl.querySelector('.chat-msg-content');
                    if (_ct && !_ct.querySelector('.group-agent-name')) {
                        const _nd = document.createElement('div');
                        _nd.className = 'group-agent-name';
                        _nd.style.cssText = `color:${_co};font-size:11px;font-weight:600;margin-bottom:3px;margin-left:2px;`;
                        _nd.textContent = _ag;
                        _ct.insertBefore(_nd, _ct.firstChild);
                    }
                    const _bb = _msgEl.querySelector('.chat-msg-bubble');
                    if (_bb) _bb.style.borderLeft = `3px solid ${_co}40`;
                    _msgEl.classList.add('group-agent-msg');
                }
            } else {
            appendChatBubble(
                msg.role,
                msg.content,
                msg.created_at,
                actionObj,
                msg.images || [],
                [],
                msg.thinking || [],
                container,
                _msgLlmMeta(msg)
            );
            }
        }
        _markChatRendered(_tok);
        scrollChatToBottom({ settle: true });
    } catch (e) {
        // 可能是首次使用，表还没创建。但过期的请求失败时不能画欢迎页 ——
        // 那会把新项目刚加载好的内容抹成空白。
        if (!_chatLoadStale(_tok) && projectState.currentChatSessionId === sessionToLoad && !chatState.chatSending) showChatWelcome();
    }
}

/**
 * 加载工单 AI 对话记录
 */
function ticketThinking(msg, ticketId) {
    const panel = _buildTicketThinkingEl(msg.thinking_steps || msg.thinking, msg.thinking_text, msg);
    if (panel && msg.assignments?.length) attachTicketAssignments(panel, msg, ticketId, locateTicketAssignment);
    return panel;
}

async function locateTicketAssignment(button, assignment) {
    const section = button.closest('.ticket-conversation-section');
    const scope = section || button.closest('#chatMessages');
    if (!scope || button.disabled) return;
    const pid = projectState.currentProjectId;
    const tid = assignment.ticket_id;
    const selector = '[data-log-id="'+CSS.escape(assignment.log_id)+'"]';
    const current = () => button.isConnected && pid === projectState.currentProjectId &&
        (!section || section.id === 'ticket-section-'+tid);
    button.disabled = true;
    try {
        let target = scope.querySelector(selector);
        if (!target && section && current()) {
            // Project feed is capped. Load only the referenced event into this ticket's older records.
            const data = await originalApi(`/projects/${encodeURIComponent(pid)}/chat/ticket/${encodeURIComponent(tid)}/conversations`);
            if (!current()) return;
            const event = data.ticket?.id === tid && data.messages?.find(m =>
                m.id === assignment.log_id && m.is_event && m.event_type === 'assign' && m.agent_type === assignment.agent);
            if (event) {
                target = scope.querySelector(selector);
                if (!target) {
                    target = _buildTicketEventEl(event);
                    scope.querySelector('.ticket-section-messages').prepend(target);
                }
            }
        }
        if (!current()) return;
        if (!target) { showToast('这条接单记录已不可用', 'warning'); return; }
        target.tabIndex = -1;
        target.focus({preventScroll:true});
        target.scrollIntoView({block:'center',behavior:'smooth'});
        target.classList.add('ta-located');
        setTimeout(()=>target.classList.remove('ta-located'),2200);
    } catch (_) {
        if (current()) showToast('没有读到接单记录，请重试', 'warning');
    } finally { button.disabled = false; }
}

async function loadTicketConversations(ticketId) {
    const controls = createRenderActions();
    if (!projectState.currentProjectId || !ticketId) return;
    const _tok = _chatLoadStart();

    // 先移除旧的工单 header，防止重复插入
    document.querySelectorAll('.chat-job-header').forEach(el => el.remove());

    const container = document.getElementById('chatMessages');
    container.innerHTML = '<div class="chat-typing"><div class="chat-typing-dot"></div><div class="chat-typing-dot"></div><div class="chat-typing-dot"></div></div>';

    try {
        const resp = await originalApi(`/projects/${projectState.currentProjectId}/chat/ticket/${ticketId}/conversations`);
        const messages = resp.messages || [];
        const ticket = resp.ticket || {};

        // 过期就撤：这批是上一个项目 / 上一个工单的记录
        if (_chatLoadStale(_tok)) return;

        container.innerHTML = '';

        // 添加工单信息头（插到 #chatPanelBody 之前，即 chat header 和 body 中间）
        if (ticket.title) {
            chatState.chatCurrentTicketTitle = ticket.title;
            const header = document.createElement('div');
            header.className = 'chat-job-header';
            controls.mount(header, `
                <div class="job-status-dot" style="background: ${getStatusColor(ticket.status)}"></div>
                <div class="job-title">${escapeHtml(ticket.title)}</div>
                <span class="job-tasks-btn" ${controls.click(() => _openTicketTasksPanel(ticketId))} title="查看该工单的后台任务（编译/自测/playtest 等控制台输出）">📟 后台任务</span>
                <span class="job-close-btn" ${controls.click(() => clearJobSelection())} title="取消选择">✕</span>
            `);
            const chatPanelBody = document.getElementById('chatPanelBody');
            if (chatPanelBody) {
                chatPanelBody.parentElement.insertBefore(header, chatPanelBody);
            } else {
                container.parentElement.insertBefore(header, container);
            }
        }

        if (messages.length === 0) {
            container.innerHTML = `
                <div class="chat-job-hint">
                    <div class="hint-icon">📭</div>
                    <div class="hint-text">该工单暂无 AI 对话记录</div>
                </div>
            `;
            return;
        }

        for (const msg of messages) {
            // ── 编排事件（非 LLM，来自 ticket_logs）────────────────────
            if (msg.is_event) {
                const evEl = _buildTicketEventEl(msg);
                if (evEl) container.appendChild(evEl);
                continue;
            }
            // ── 评论（人工 / Agent 回复）→ 独立聊天气泡 ───────────────
            if (msg.is_comment || msg.type === 'comment') {
                container.appendChild(_buildTicketCommentAsChatMsg({
                    id: msg.id,
                    ticket_id: ticketId,
                    author: msg.author || (msg.author_type === 'human' ? '你' : 'Agent'),
                    author_type: msg.author_type || (msg.role === 'user' ? 'human' : 'agent'),
                    content: msg.content || '',
                    phase: msg.phase || null,
                    created_at: msg.created_at,
                }));
                continue;
            }
            if (msg.is_agent) {
                // Agent 消息带标签
                const agentBadge = msg.agent_type ? `<div class="chat-agent-badge">${escapeHtml(msg.agent_type)} / ${escapeHtml(msg.action || '')}</div>` : '';
                const panel = msg.role === 'assistant' && msg.assignments?.length ? ticketThinking(msg, ticketId) : null;
                if (panel) container.appendChild(panel);
                const metaInfo = msg.model && !panel
                    ? '<span class="ticket-reply-meta">' + [msg.model, (msg.duration_ms ?? '—')+'ms',
                        (msg.input_tokens ?? '—')+'→'+(msg.output_tokens ?? '—')+' tokens'].map(v => escapeHtml(v)).join(' · ') + '</span>'
                    : '';

                const msgEl = document.createElement('div');
                msgEl.className = `chat-msg ${msg.role}`;
                // llm_call 类日志的跳转锚点：后端把 _chat_anchor 标成了 '<conv_id>_resp'，
                // 正好是这里 assistant 气泡的 msg.id（chat.py 给回复消息拼的）
                msgEl.dataset.logId = msg.id || '';
                controls.mount(msgEl, `
                    ${msg.role === 'user'
                        ? '<div class="chat-msg-avatar">👤</div>'
                        : _buildTicketAssistantAvatar(controls, msg.model, msg.agent_type)}
                    <div class="chat-msg-content">
                        ${agentBadge}
                        <div class="chat-msg-bubble">${formatChatContent(controls, msg.content)}</div>
                        <div class="chat-msg-time">${formatTime(msg.created_at)} ${metaInfo}</div>
                    </div>
                `);
                container.appendChild(msgEl);
            } else {
                let actionObj = null;
                if (msg.action_data) {
                    try { actionObj = typeof msg.action_data === 'string' ? JSON.parse(msg.action_data) : msg.action_data; }
                    catch { actionObj = null; }
                }
                appendChatBubble(msg.role, msg.content, msg.created_at, actionObj,
                    msg.images || [], [], msg.thinking || [], null, _msgLlmMeta(msg));
            }
        }
        _markChatRendered(_tok);
        scrollChatToBottom();
    } catch (e) {
        if (_chatLoadStale(_tok)) return;
        container.innerHTML = `
            <div class="chat-job-hint">
                <div class="hint-icon">❌</div>
                <div class="hint-text">加载失败: ${escapeHtml(e.message)}</div>
            </div>
        `;
    }
}

/**
 * 加载项目下所有工单对话（统一 Feed）
 */
async function loadAllTicketConversations() {
    const controls = createRenderActions();
    if (!projectState.currentProjectId) return;
    const _tok = _chatLoadStart();

    const container = document.getElementById('chatMessages');
    // 移除旧的 job header
    document.querySelectorAll('.chat-job-header').forEach(el => el.remove());
    container.innerHTML = '<div class="chat-typing"><div class="chat-typing-dot"></div><div class="chat-typing-dot"></div><div class="chat-typing-dot"></div></div>';

    try {
        const resp = await originalApi(`/projects/${projectState.currentProjectId}/chat/tickets/conversations`);
        const tickets = resp.tickets || [];
        // 过期就撤：这是上一个项目的工单 Feed
        if (_chatLoadStale(_tok)) return;
        container.innerHTML = '';

        if (tickets.length === 0) {
            container.innerHTML = `
                <div class="chat-job-hint">
                    <div class="hint-icon">📭</div>
                    <div class="hint-text">暂无工单对话记录</div>
                </div>`;
            return;
        }

        for (const t of tickets) {
            // 工单 section 容器
            const section = document.createElement('div');
            section.className = 'ticket-conversation-section';
            section.id = `ticket-section-${t.id}`;

            // section header
            const header = document.createElement('div');
            header.className = 'ticket-section-header';
            header.innerHTML = `
                <span class="job-status-dot" style="background:${getStatusColor(t.status)}"></span>
                <span class="ticket-section-title">${escapeHtml(t.title)}</span>
                <span class="ticket-section-status">${getStatusLabel(t.status)}</span>
            `;
            header.onclick = () => selectTicketForChat(t.id, t.title);
            section.appendChild(header);

            // messages
            const msgArea = document.createElement('div');
            msgArea.className = 'ticket-section-messages';

            if (t.messages.length === 0) {
                msgArea.innerHTML = '<div style="color:var(--text-muted);font-size:11px;padding:4px 12px;">暂无记录</div>';
            } else {
                // 限制每个工单默认渲染最近 35 条消息，防止 1500+ 条消息同时做 Markdown 解析锁死浏览器主线程
                const MAX_FEED_MSGS = 35;
                const recentMsgs = t.messages.length > MAX_FEED_MSGS
                    ? t.messages.slice(-MAX_FEED_MSGS)
                    : t.messages;
                if (t.messages.length > MAX_FEED_MSGS) {
                    const skippedEl = document.createElement('div');
                    skippedEl.className = 'ticket-feed-log-entry';
                    skippedEl.style.cssText = 'color:var(--text-muted);font-size:11px;text-align:center;padding:4px 0;';
                    skippedEl.textContent = `⋯ 已省略早期 ${t.messages.length - MAX_FEED_MSGS} 条记录（点击工单标题查看完整历史）`;
                    msgArea.appendChild(skippedEl);
                }
                for (const msg of recentMsgs) {
                    if (msg.type === 'log') {
                        // 状态变更日志条目
                        const logEl = document.createElement('div');
                        logEl.className = 'ticket-feed-log-entry';
                        logEl.dataset.logId = msg.id || '';
                        const actionLabel = {assign:'接单', complete:'完成', accept:'验收通过', reject:'验收不通过', error:'异常', start:'开始'}[msg.action] || msg.action;
                        logEl.innerHTML = `<span class="log-agent">${escapeHtml(msg.agent_type)}</span> <span class="log-action">${escapeHtml(actionLabel)}</span> ${msg.message ? '<span class="log-msg">'+escapeHtml(msg.message.substring(0,80))+'</span>' : ''} <span class="log-time">${formatTime(msg.created_at)}</span>`;
                        msgArea.appendChild(logEl);
                    } else if (msg.type === 'comment') {
                        // 评论 → 独立聊天气泡（问/答拆开，不嵌套）
                        if (!msg.ticket_id) msg.ticket_id = t.id;
                        msgArea.appendChild(_buildTicketCommentEl(msg));
                    } else {
                        // Agent 对话消息（LLM conversation）
                        const agentBadge = msg.agent_type ? `<div class="chat-agent-badge">${escapeHtml(msg.agent_type)} / ${escapeHtml(msg.action || '')}</div>` : '';
                        // thinking 步骤展示（assistant 回复前插入思考面板，与 AI 助手效果一致）
                        if (msg.role === 'assistant') {
                            const thinkEl = ticketThinking(msg, t.id);
                            if (thinkEl) msgArea.appendChild(thinkEl);
                        }
                        const msgEl = document.createElement('div');
                        msgEl.className = `chat-msg ${msg.role}`;
                        const replyBtn = msg.role === 'assistant'
                            ? `<button class="tfc-reply-trigger" title="评论此回复" ${controls.click((_event, node) => _openFeedReplyBox(node, t.id))}>💬</button>`
                            : '';
                        // 长内容气泡折叠（超过 600 字符时初始只渲染前 600 字符预览，展开时再按需渲染全文，避免同步解析几万字 Markdown 卡死页面）
                        const content = msg.content || '';
                        const isLong = content.length > 600;
                        const previewContent = isLong ? (content.slice(0, 600) + '\n\n…') : content;
                        const bubbleId = `tbbl-${Math.random().toString(36).slice(2,8)}`;
                        controls.mount(msgEl, `
                            ${msg.role === 'user'
                                ? '<div class="chat-msg-avatar">📝</div>'
                                : _buildTicketAssistantAvatar(controls, msg.model, msg.agent_type)}
                            <div class="chat-msg-content">
                                ${agentBadge}
                                <div class="chat-msg-bubble${isLong ? ' tfc-bubble-collapsed' : ''}" id="${bubbleId}">${formatChatContent(controls, previewContent)}</div>
                                ${isLong ? `<button class="tfc-expand-btn" ${controls.click((_event, node) => _toggleTicketBubble(bubbleId, node))}>展开 ▾</button>` : ''}
                                <div class="chat-msg-time">${formatTime(msg.created_at)}${replyBtn}</div>
                            </div>`);
                        if (isLong) {
                            const bEl = msgEl.querySelector(`#${bubbleId}`);
                            if (bEl) bEl._fullRawContent = content;
                        }
                        msgArea.appendChild(msgEl);
                    }
                }
            }
            section.appendChild(msgArea);
            container.appendChild(section);
        }

        _markChatRendered(_tok);
        // 如果有选中的工单，滚动定位
        if (chatState.chatCurrentTicketId) {
            setTimeout(() => scrollToTicketSection(chatState.chatCurrentTicketId), 100);
        } else {
            scrollChatToBottom();
        }
    } catch (e) {
        if (_chatLoadStale(_tok)) return;
        container.innerHTML = `
            <div class="chat-job-hint">
                <div class="hint-icon">❌</div>
                <div class="hint-text">加载失败: ${escapeHtml(e.message)}</div>
            </div>`;
    }
}

/**
 * 滚动到指定工单 section 并高亮
 */
function scrollToTicketSection(ticketId) {
    const section = document.getElementById(`ticket-section-${ticketId}`);
    if (section) {
        section.scrollIntoView({ behavior: 'smooth', block: 'start' });
        section.classList.add('ticket-section-highlight');
        setTimeout(() => section.classList.remove('ticket-section-highlight'), 2000);
    }
}

/**
 * 从工单属性面板的评论气泡定位到右侧工单对话面板中的对应条目
 */
async function locateInTicketFeed(ticketId, commentId) {
    if (typeof ticketState.ticketFullscreen !== 'undefined' && ticketState.ticketFullscreen) {
        toggleTicketFullscreen();
    }
    if (!chatState.chatPanelOpen) toggleChatPanel();

    const doLocate = () => {
        // 先滚到 ticket section
        const section = document.getElementById(`ticket-section-${ticketId}`);
        if (section) {
            section.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }
        // 再找同 comment id 的气泡（data-comment-id）
        const commentEl = document.querySelector(`[data-comment-id="${CSS.escape(commentId)}"]`);
        if (commentEl) {
            setTimeout(() => {
                commentEl.scrollIntoView({ behavior: 'smooth', block: 'center' });
                commentEl.classList.add('tfc-comment-highlight');
                setTimeout(() => commentEl.classList.remove('tfc-comment-highlight'), 2000);
            }, 300);
        }
    };

    if (chatState.chatMode === 'job') {
        doLocate();
    } else {
        setChatMode('job');
        // 等待 loadAllTicketConversations 渲染完成再定位
        setTimeout(doLocate, 600);
    }
}

/**
 * 初始化群聊界面（首次进入时显示欢迎，不加载工单历史）
 */
function _renderGroupWelcome() {
    const controls = createRenderActions();
    const container = document.getElementById('groupChatMessages');
    if (!container) return;
    controls.mount(container, `
        <div class="chat-welcome">
            <div class="chat-welcome-icon">👥</div>
            <div class="chat-welcome-title">Agent 群聊</div>
            <div class="chat-welcome-desc">
                在这里你可以和所有 Agent 一起讨论<br>
                <small>输入 @DevAgent、@TestAgent、@OrchestratorAgent 可直接呼叫指定 Agent</small>
            </div>
            <div class="group-chat-agent-tags" style="display:flex;gap:8px;justify-content:center;margin-top:12px;flex-wrap:wrap;">
                <span class="group-agent-tag" ${controls.click(() => insertMention('@DevAgent '))} style="background:#58a6ff20;color:var(--ads-c-58a6ff);border:1px solid #58a6ff40;">👨‍💻 @DevAgent</span>
                <span class="group-agent-tag" ${controls.click(() => insertMention('@TestAgent '))} style="background:#3fb95020;color:var(--ads-c-3fb950);border:1px solid #3fb95040;">🧪 @TestAgent</span>
                <span class="group-agent-tag" ${controls.click(() => insertMention('@OrchestratorAgent '))} style="background:#d2a8ff20;color:var(--ads-c-d2a8ff);border:1px solid #d2a8ff40;">🎯 @OrchestratorAgent</span>
            </div>
            <div style="display:flex;justify-content:center;gap:8px;margin-top:10px;flex-wrap:wrap;">
                <button class="group-agent-tag" ${controls.click(() => startNewGroupChat())}
                        style="background:transparent;color:var(--text-muted);border:1px dashed var(--border);cursor:pointer;padding:4px 12px;border-radius:12px;font-size:12px;">
                    🆕 新群聊
                </button>
            </div>
        </div>`);
}

/** 渲染一块黑板卡（刷新还原用），按全屏状态决定内联 or 左侧栏 */
function _renderGroupBoardCard(board) {
    const controls = createRenderActions();
    const groupContainer = document.getElementById('groupChatMessages');
    if (!groupContainer) return;
    // 旧黑板卡清掉，避免刷新还原时重复堆叠
    groupContainer.querySelectorAll(':scope > .group-board-card').forEach(el => el.remove());
    document.getElementById('groupBoardSidebar')?.replaceChildren();
    const boardCard = document.createElement('div');
    boardCard.className = 'group-board-card';
    controls.mount(boardCard, `<div class="group-board-title">🧠 黑板</div><div class="group-board-body">${_renderBoardSummary(controls, board)}</div>`);
    groupContainer.appendChild(boardCard);
    _syncGroupBoardPlacement();
}

function _appendGroupError(container, message) {
    const notice = document.createElement('div');
    notice.className = 'group-board-thought';
    notice.style.color = 'var(--ads-c-ef4444)';
    notice.textContent = `⚠️ ${message || '群聊出错'}`;
    container.appendChild(notice);
}

/**
 * 刷新/进群聊 Tab 时还原上一场群聊（会话消息 + 黑板）。
 * 无历史则渲染欢迎页。
 */
async function _restoreGroupChat() {
    const tok = _chatLoadStart();
    const controls = createRenderActions();
    const container = document.getElementById('groupChatMessages');
    if (!container || !projectState.currentProjectId) { _renderGroupWelcome(); return; }
    try {
        const sessData = await api(`/projects/${projectState.currentProjectId}/chat/sessions?limit=10`);
        if (_chatLoadStale(tok)) return;
        const groupSession = (sessData.sessions || []).find(s => s.source === 'group');
        if (!groupSession) { _renderGroupWelcome(); return; }
        chatState.currentGroupSessionId = groupSession.id;

        const sessResp = await api(`/projects/${projectState.currentProjectId}/chat/sessions/${groupSession.id}/messages`);
        if (_chatLoadStale(tok)) return;
        const messages = sessResp.messages || [];
        if (!messages.length) { _renderGroupWelcome(); return; }

        container.innerHTML = '';
        for (const msg of messages) {
            let actionObj = null;
            if (msg.action_data) { try { actionObj = JSON.parse(msg.action_data); } catch { actionObj = null; } }
            if (actionObj?.type === 'group_board_incomplete') {
                _appendGroupError(container, msg.content);
            } else if (msg.kind === 'system' || (actionObj && actionObj.type === 'group_board_summary')) {
                // 收敛结论卡
                const c = document.createElement('div');
                c.className = 'group-board-converge';
                controls.mount(c, `<div class="group-board-title" style="color:var(--ads-c-d2a8ff);">🎯 收敛结论</div><div>${formatChatContent(controls, msg.content)}</div>`);
                container.appendChild(c);
            } else if (msg.kind === 'utterance' || (actionObj && actionObj.type === 'group_agent_reply')) {
                const _name = msg.speaker || (actionObj && actionObj.agent) || '';
                const info = _agentDisplayInfo(_name);
                appendGroupAgentBubble(info.name, info.emoji, info.color, msg.content, msg.created_at);
            } else {
                // 用户消息
                appendChatBubble('user', msg.content, msg.created_at, null,
                    msg.images || [], [], msg.thinking || [], container);
            }
        }

        // 还原黑板
        try {
            const boardResp = await api(`/projects/${projectState.currentProjectId}/chat/group/board?session_id=${groupSession.id}`);
            if (_chatLoadStale(tok)) return;
            if (boardResp.board) _renderGroupBoardCard(boardResp.board);
        } catch (_) {}

        scrollChatToBottom();
    } catch (_) {
        if (!_chatLoadStale(tok)) _renderGroupWelcome();
    }
}

function loadGroupChat() {
    const container = document.getElementById('groupChatMessages');
    if (!container) return;
    // 已有内容则不重置（保留对话记录）
    if (container.children.length > 0) {
        scrollChatToBottom();
        return;
    }
    // 尝试还原上一场群聊；无历史则显示欢迎页
    _restoreGroupChat();
}

/**
 * 在聊天输入框插入 @mention
 */
function insertMention(text) {
    const input = document.getElementById('chatInput');
    if (!input) return;
    const cur = input.value;
    input.value = cur ? cur + ' ' + text : text;
    input.focus();
    autoResizeChatInput();
}

export {
    _appendGroupError,
    _chatSessionTitles,
    _closeChatOverlayPanels,
    _refreshHistoryRunningState,
    _renderGroupWelcome,
    _selectedMaterialIds,
    _sendChatStreaming,
    _sessionApiBase,
    _sessionDisplayTitle,
    _sessionMaterialPickerHtml,
    _updateChatPanelSessionTitle,
    abortChatStreaming,
    collectBubbleImage,
    deleteAllChatSessions,
    loadAllTicketConversations,
    loadChatHistory,
    loadGroupChat,
    loadMemoryPanel,
    loadTicketConversations,
    locateInTicketFeed,
    newChatSession,
    refreshSessionMaterials,
    switchChatSession,
    toggleChatHistory,
    toggleMemoryPanel,
    toggleSessionMaterials,
};
