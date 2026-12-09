import { API, _persistChatWorkspace } from '../app.js';
import { loadLogs } from './activity-log.js';
import { clearLogPanel, loadAgentList, loadLogPanelHistory, showToast } from './agents.js';
import { api, requestRaw } from './api.js';
import { loadAutomationPanel } from './automation.js';
import { showChatWelcome } from './chat-files.js';
import { _destroyAllSplitPanes, _updateFullscreenProjectLabel, setChatMode } from './chat-panel.js';
import { syncChatSessionInfo } from './chat-session-info.js';
import { _closeChatOverlayPanels, loadAllTicketConversations, loadChatHistory, loadGroupChat, refreshSessionMaterials } from './chat-sessions.js';
import { _cliClearMem } from './chat-thinking.js';
import { loadBugs, loadDeliveryPage, loadEnvironments } from './delivery.js';
import { createRenderActions, uiNode } from './dom/list-controls.js';
import { escHtml } from './dom/text.js';
import {
    loadOpenSpecDashboard, loadOpenSpecStatus, loadProjectCommands, loadProjectHooks,
    loadProjectRules, loadProjectSkills,
} from './extension-search.js';
import { loadMCPStatus, switchBundleTab } from './extensions.js';
import { startGlobalLogPolling, stopGlobalLogPolling } from './observability.js';
import { loadChatTrace, loadFlowPage, loadPipeline, loadStats, startAgentMonitor, stopAgentMonitor } from './pipeline.js';
import {
    _syncNavGroupForTab, loadProjectTraitsEditor, loadProjectUEConfig, loadSOPFlow,
    loadSettingsGeneral, loadSettingsRepo,
} from './project-settings.js';
import { loadProjectDetail, loadProjects, refreshBoard, updateBreadcrumb } from './projects.js';
import { loadRequirements, loadTicketGraph, loadTicketList } from './requirements.js';
import { loadRoadmap } from './roadmap.js';
import { loadAgentToolsStatus, loadSettingsKnowledge } from './settings.js';
import { adsShell } from './shell.js';
import { connectSSE, disconnectSSE } from './sse.js';
import { chatState, extensionsState, projectState, repoState } from './state.js';
import { _clearTicketDrawerContent, closeDrawer } from './ticket-artifacts.js';
import { loadRepoPage } from './workspace-files.js';
import { loadProjectCanvas, resetProjectCanvas } from './project-canvas.js';

// ==================== 页面切换 ====================

function showPage(pageId) {
    document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));
    const page = document.getElementById(pageId);
    if (page) page.classList.add('active');
}

function showProjectList() {
    resetProjectCanvas();
    projectState.workbenchProjectId = null;
    projectState.currentProjectId = null;
    projectState.currentProject = null;
    if (typeof adsShell !== 'undefined') adsShell.leaveProject();
    closeDrawer({ clear: true });   // 切走时收起并清空，避免下次进项目仍显示旧工单
    disconnectSSE();
    showPage('projectListPage');
    initGlobalSidebarState();  // 恢复全局侧栏收起/展开偏好
    updateBreadcrumb([{ text: '项目列表', onClick: showProjectList }]);
    loadProjects();
    // 聊天面板切换到全局模式
    _updateChatPanelForContext();
    // 启动全局日志轮询
    startGlobalLogPolling();
    _persistChatWorkspace();
}

function showProjectDetail(projectId, chatOptions) {
    const prevProjectId = projectState.workbenchProjectId;
    if (prevProjectId !== projectId) resetProjectCanvas();
    projectState.workbenchProjectId = projectId;
    projectState.currentProjectId = projectId;
    if (projectState.currentProject?.id !== projectId) {
        projectState.currentProject = window._projectList?.find(p => p.id === projectId) || null;
    }
    chatState.slashCommands = []; chatState.slashCommandsProjectId = ''; // 切换项目时重新加载命令列表
    stopGlobalLogPolling(); // 切換到項目頁面，停止全局輪詢
    showPage('projectPage');
    // 先写面包屑占位，避免 enterProject 异常时路径一直停在「项目列表」
    updateBreadcrumb([
        { text: '项目列表', onClick: showProjectList },
        { text: '加载中…' },
    ]);
    // 切项目（含列表→项目）必须清掉旧工单抽屉：壳层会按偏好重新打开右栏，旧 drawerBody 会原样挂回来
    if (prevProjectId !== projectId) {
        closeDrawer({ clear: true, persistRight: false });
    }
    try {
        if (typeof adsShell !== 'undefined') {
            adsShell.enterProject();
        }
    } catch (e) {
        console.error('adsShell.enterProject failed:', e);
    }
    // enterProject 可能按偏好把右栏工单 Tab 再打开——再清一次内容，避免旧项目工单残留
    if (prevProjectId !== projectId) {
        _clearTicketDrawerContent();
    }
    _updateChatPanelForContext(chatOptions);
    loadProjectDetail();
    connectSSE(projectId);
    // 清空日志面板并加载该项目历史日志
    clearLogPanel();
    loadLogPanelHistory();
    // 切换项目时重置仓库文件预览区，避免显示上一个项目的文件
    const repoPreview = document.getElementById('repoFilePreview');
    if (repoPreview) repoPreview.innerHTML = '<div class="file-preview-empty"><div class="emoji">📄</div><p>选择文件查看内容</p></div>';
    repoState.activeTreeItem = null;
    // 预热项目 MCP server（fire-and-forget），让 server 在首次对话前完成初始化
    requestRaw(`${API}/projects/${projectId}/mcp/warmup`, { method: 'POST' }).catch(() => {});
    _persistChatWorkspace();
}

/**
 * 当前 #chatMessages 里装的是「谁的」内容。
 *
 * 光看 DOM 里有没有气泡是不够的：切项目时右侧面板可能是关着的，
 * 上一个项目的气泡会原地留着。等用户再打开面板，
 * `_chatMessagesHasContent()` 看到一堆气泡就判定"已经加载过了"，
 * 于是标题写着新项目、内容还是旧项目 —— 串台就是这么来的。
 */
let _chatRenderedFor = null;

/** 内容归属标识：项目 + 模式 + 工单（工单对话是按工单分的） */
function _chatContextToken() {
    const ticketPart = chatState.chatMode === 'job' ? (chatState.chatCurrentTicketId || 'all') : '';
    return `${chatState.chatMode}|${projectState.currentProjectId || 'global'}|${ticketPart}`;
}

/**
 * context 代号。每次 project / mode / ticket 变化就 +1。
 *
 * 为什么光有 token 字符串不够：所有加载函数都是 async，`_markChatRendered()`
 * 在它们**结尾**执行，读到的是那一刻的全局变量。于是
 *
 *   1. A 项目的 loadChatHistory 起飞，await 在路上
 *   2. 用户点了 B，currentProjectId 同步变成 B，第二个加载起飞
 *   3. **A 的响应后返回**：铺完 A 的气泡，调 _markChatRendered()，
 *      这时算出来的 token 已经是 B 的 —— A 的内容被盖上了 B 的戳
 *   4. hasContent() 从此返回 true，再也不会重载
 *
 * 一个迟到的响应伪造了归属标识。所以标识必须绑在"哪一次加载"上，
 * 而不是"什么时候盖戳"。
 *
 * 用递增的代号而不是比较 token 字符串：A→B→A 转一圈回来 token 又相等了，
 * 但代号已经从 1 走到 3，那个 gen=1 的在途请求依然作废。
 */
let _chatCtxGen = 0;
let _chatCtxSeen = null;

/**
 * 惰性探测 context 变化并推进代号。
 * 不用在每个 currentProjectId / chatMode / chatCurrentTicketId 赋值点埋钩子 ——
 * 那种做法漏一个就是一个 bug，而这里只要值变了就一定被发现。
 */
function _chatCtxTick() {
    const cur = _chatContextToken();
    if (cur !== _chatCtxSeen) {
        _chatCtxSeen = cur;
        _chatCtxGen++;
    }
    return _chatCtxGen;
}

/** 加载开始时取一张"凭证"，带走当时的代号和归属 */
function _chatLoadStart() {
    return { gen: _chatCtxTick(), ctx: _chatContextToken() };
}

/** 凭证是否已过期（await 期间用户切了项目 / 模式 / 工单） */
function _chatLoadStale(tok) {
    return !tok || tok.gen !== _chatCtxTick();
}

/**
 * 渲染完一批消息后调一次，声明"现在装的是这个 context 的内容"。
 * @param {{gen:number, ctx:string}} [tok] 本次加载起飞时的凭证。
 *   传了就必须验：过期说明这批内容属于上一个 context，不许冒名顶替。
 */
function _markChatRendered(tok) {
    if (tok) {
        if (_chatLoadStale(tok)) return;
        _chatRenderedFor = tok.ctx;
        return;
    }
    _chatRenderedFor = _chatContextToken();
}

/** 消息区是否已有真实内容（气泡/确认卡）；有则禁止无脑 reload */
function _chatMessagesHasContent() {
    const el = document.getElementById('chatMessages');
    if (!el) return false;
    _chatCtxTick();   // 顺手把代号推到最新，让在途的旧请求作废
    // 装的是别的项目/工单的东西时，等同于"空"——必须重新加载
    if (_chatRenderedFor !== _chatContextToken()) return false;
    return !!(el.querySelector('.chat-msg, .chat-confirm-card, .chat-action-card'));
}

/**
 * 按当前模式重新加载消息区。
 *
 * 调用方原来都是写死的 `loadChatHistory()`，只覆盖了 global 模式；
 * 停在「工单」Tab 时切项目，装的还是上一个项目的工单 Feed。
 */
function _reloadChatForCurrentMode() {
    if (chatState.chatSending || chatState.streamAbortController) return;
    if (_chatReloadSuppressed) return;
    if (chatState.chatMode === 'job') { loadAllTicketConversations(); return; }
    if (chatState.chatMode === 'group') { loadGroupChat(); return; }
    loadChatHistory();
}

/**
 * 调用方自己马上就要加载内容时，用它挡住 openRight / setRightTab 顺手补载的那一次。
 * 两个请求同时在飞，后返回的会盖掉先返回的，顺序不由我们决定。
 */
let _chatReloadSuppressed = false;
function _withChatReloadSuppressed(fn) {
    _chatReloadSuppressed = true;
    try { fn(); } finally { _chatReloadSuppressed = false; }
}

/** 上次聊天 context 对应的 projectId（用于同项目内跳过清空） */
let _lastChatContextProjectId = undefined;

/** 会话标题是不是磁盘路径。路径出现在「AI 助手」旁边会看起来像当前工作区。 */
function _looksLikeFsPath(t) {
    const s = String(t || '').trim();
    if (!s) return false;
    return /^[A-Za-z]:[\\/]/.test(s) || s.startsWith('\\\\') || (s.startsWith('/') && /[\\/]/.test(s.slice(1)));
}

function _clearChatPanelSessionTitle() {
    const el = document.getElementById('chatPanelSessionTitle');
    if (!el) return;
    el.textContent = '';
    el.title = '';
    el.style.display = 'none';
}

/** 聊天标题：项目内带项目名；全局明确写成「全局」，避免旁边再挂一条仓库路径。 */
function _applyChatPanelTitle() {
    const titleEl = document.getElementById('chatPanelTitle');
    if (!titleEl) return;
    if (typeof chatState.chatMode !== 'undefined' && chatState.chatMode === 'job') {
        titleEl.textContent = '工单对话';
        return;
    }
    if (typeof chatState.chatMode !== 'undefined' && chatState.chatMode === 'group') {
        titleEl.textContent = 'Agent 群聊';
        return;
    }
    const name = projectState.currentProjectId ? (projectState.currentProject?.name || '') : '';
    titleEl.textContent = projectState.currentProjectId ? `AI 助手 · ${name || '本项目'}` : 'AI 助手 · 全局';
}

/**
 * 根据当前是否在项目内，更新聊天面板的模式栏和欢迎消息
 * @param {{force?: boolean}} [opts] force=true 时即使同项目也强制重载
 */
function _updateChatPanelForContext(opts = {}) {
    const modeBar = document.getElementById('chatModeBar');
    const modeBtn = document.getElementById('chatModeBtn');
    const msgContainer = document.getElementById('chatMessages');
    const sameContext = !opts.force && (_lastChatContextProjectId === projectState.currentProjectId);

    if (projectState.currentProjectId) {
        if (modeBar) modeBar.style.display = '';
        if (modeBtn) modeBtn.style.display = '';
        _applyChatPanelTitle();
        _updateFullscreenProjectLabel();
    } else {
        if (modeBar) modeBar.style.display = 'none';
        if (modeBtn) modeBtn.style.display = 'none';
        if (chatState.chatMode !== 'global') setChatMode('global', { deferHistory: true });
        _applyChatPanelTitle();
        _updateFullscreenProjectLabel();
    }

    // 同项目（含退出全屏再进详情）只刷新标题；若消息区仍是空欢迎页则补载历史
    if (sameContext) {
        if (!opts.deferHistory && chatState.chatPanelOpen && !chatState.chatSending && !chatState.streamAbortController && !_chatMessagesHasContent()) {
            _reloadChatForCurrentMode();
        }
        return;
    }

    // 切换 context 时：若有进行中的请求，只清理 UI 状态，不中断后台请求
    chatState.activeSend = null;
    if (document.body.classList.contains('chat-split')) _destroyAllSplitPanes();
    chatState.streamAbortController = null;
    chatState.pendingMcpCards = [];
    if (chatState.chatSending) {
        chatState.chatSending = false;
        document.getElementById('chatSendBtn') && (document.getElementById('chatSendBtn').disabled = false);
        document.getElementById('chatTyping')?.remove();
        if (typeof projectState.thinkingESrc !== 'undefined' && projectState.thinkingESrc) {
            projectState.thinkingESrc.close(); projectState.thinkingESrc = null;
        }
    }

    // v0.20：切换 context 时重置当前会话（新 context 会懒加载最近会话）
    projectState.currentChatSessionId = null;
    syncChatSessionInfo();
    _clearChatPanelSessionTitle();
    chatState.chatSentDocs = {};
    // 推进 context 代号：此刻还在飞的那些请求全部作废，回来时不许再往面板里铺内容
    _chatCtxTick();
    _chatRenderedFor = null;
    _cliClearMem();  // 切项目时清空内存任务，避免跨项目串台
    // 工单选择是上一个项目的，不清掉会带着旧 ticketId 去新项目查（查不到 / 查错）
    chatState.chatCurrentTicketId = null;
    chatState.chatCurrentTicketTitle = '';
    document.querySelectorAll('.chat-job-header').forEach(el => el.remove());
    // 群聊是另一个容器（#groupChatMessages），loadGroupChat 只看 children.length
    // 就决定"已经加载过了"。切项目不清它，群聊 Tab 会原样显示上一个项目的讨论。
    const groupBox = document.getElementById('groupChatMessages');
    if (groupBox) groupBox.replaceChildren();
    document.getElementById('groupBoardSidebar')?.replaceChildren();
    // 群聊会话随项目切换重置：新项目 = 新群聊 = 新黑板
    chatState.currentGroupSessionId = null;
    _closeChatOverlayPanels();
    refreshSessionMaterials();

    _lastChatContextProjectId = projectState.currentProjectId;

    chatState.chatHistory = [];
    msgContainer?.replaceChildren();
    if (chatState.chatPanelOpen && !opts.deferHistory) {
        showChatWelcome();
        _reloadChatForCurrentMode();
    }
}

function switchTab(tab, target) {
    // 壳层：记录当前页面并回到页面视图（文档 Tab 仍保留）
    if (typeof adsShell !== 'undefined' && adsShell.isProjectShell()) {
        adsShell.notifyPage(tab);
    }

    // 侧栏导航高亮（主导航项 + 所属分组）
    document.querySelectorAll('.nav-item').forEach(n => n.classList.remove('active'));
    const activeNav = document.querySelector(`.nav-item[data-tab="${tab}"]`);
    if (activeNav) activeNav.classList.add('active');
    _syncNavGroupForTab(tab);

    // 内容区切换
    document.querySelectorAll('.tab-content').forEach(t => t.classList.remove('active'));
    const tabEl = document.getElementById(`tab-${tab}`);
    if (tabEl) tabEl.classList.add('active');

    // 按需加载数据（切走时停止不需要的轮询）
    if (tab !== 'agents') stopAgentMonitor();
    if (tab === 'canvas') return loadProjectCanvas(target);
    if (tab === 'board') return refreshBoard();
    if (tab === 'requirements') loadRequirements();
    if (tab === 'ticket-list') loadTicketList();
    if (tab === 'ticket-graph') loadTicketGraph();
    if (tab === 'pipeline' && projectState.currentPipelineReqId) loadPipeline(projectState.currentPipelineReqId);
    if (tab === 'repo') loadRepoPage();
    if (tab === 'flow') return loadFlowPage(target);
    if (tab === 'roadmap') loadRoadmap();
    if (tab === 'stats') loadStats();
    if (tab === 'chat-trace') loadChatTrace();
    if (tab === 'agents') startAgentMonitor();
    if (tab === 'cicd') loadDeliveryPage();
    if (tab === 'logs') loadLogs();
    if (tab === 'bugs') loadBugs();
    if (tab === 'automation') loadAutomationPanel();
    if (tab === 'settings-general') {
        loadSettingsGeneral();
        loadProjectTraitsEditor();   // v0.17: 项目特征合并进基本信息页
        loadProjectUEConfig();       // v0.18 B: UE 项目专属配置（仅 UE 项目显示）
    }
    if (tab === 'settings-repo') loadSettingsRepo();
    if (tab === 'settings-sop') loadSOPFlow();
    if (tab === 'settings-envs') loadEnvironments();
    if (tab === 'settings-agents') {
        loadAgentList();
        loadAgentToolsStatus();
        loadMCPStatus();
        loadProjectSkills();
    }
    if (tab === 'bundles') switchBundleTab(extensionsState.bundleTab);
    if (tab === 'settings-knowledge') loadSettingsKnowledge();
    if (tab === 'settings-assets') { loadArtAssetsStats(); searchArtAssets(); }
    // 外部会话：内容在主舞台 Tab 里渲染，侧栏 nav 继续高亮，用户关 Tab 后能回到这个页
    if (tab === 'external-sessions') {
        if (typeof adsShell !== 'undefined') {
            adsShell.openMain({ type: 'external-sessions', projectId: projectState.currentProjectId });
        }
    }
}

// ==================== 全局页侧边栏 ====================
const _GLOBAL_SIDEBAR_KEY = 'ads.shell.globalSidebarCollapsed';

function _globalLayoutEl() {
    return document.getElementById('globalLayout');
}

function setGlobalSidebarCollapsed(collapsed) {
    const layout = _globalLayoutEl();
    if (layout) layout.classList.toggle('sidebar-collapsed', !!collapsed);
    const title = collapsed ? '打开侧栏' : '收起侧栏';
    // 常驻工具条上的按钮：位置固定，只更新状态文案
    const btn = document.getElementById('globalSidebarToggleBtn');
    if (btn) {
        btn.title = title;
        btn.setAttribute('aria-label', title);
        btn.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
    }
    try { localStorage.setItem(_GLOBAL_SIDEBAR_KEY, collapsed ? '1' : '0'); } catch {}
}

function toggleGlobalSidebar() {
    const layout = _globalLayoutEl();
    if (!layout) return;
    setGlobalSidebarCollapsed(!layout.classList.contains('sidebar-collapsed'));
}

function initGlobalSidebarState() {
    let collapsed = false;
    try { collapsed = localStorage.getItem(_GLOBAL_SIDEBAR_KEY) === '1'; } catch {}
    setGlobalSidebarCollapsed(collapsed);
}

function switchGlobalPanel(panel) {
    // 侧栏高亮
    document.querySelectorAll('#globalSidebar .nav-item').forEach(n => n.classList.remove('active'));
    const nav = document.querySelector(`#globalSidebar .nav-item[data-global-panel="${panel}"]`);
    if (nav) nav.classList.add('active');

    // 面板切换
    document.querySelectorAll('.global-panel').forEach(p => p.classList.remove('active'));
    const panelEl = document.getElementById(`globalPanel-${panel}`);
    if (panelEl) panelEl.classList.add('active');

    // 工具条上的标题/按钮组跟随面板切换
    document.querySelectorAll('.global-toolbar [data-gt-panel]').forEach(el => {
        el.classList.toggle('on', el.dataset.gtPanel === panel);
    });

    // 按需加载（幂等，重复进入会重新拉取）
    if (panel === 'knowledge') renderGlobalKnowledge();
    if (panel === 'assets') renderGlobalAssets();
    if (panel === 'agents') renderGlobalAgents();
}

async function renderGlobalKnowledge() {
    const box = document.getElementById('globalKnowledgeList');
    if (!box) return;
    box.innerHTML = '<div class="empty-state-sm">加载中...</div>';
    try {
        const d = await api('/knowledge/global');
        const docs = d.docs || [];
        if (!docs.length) {
            box.innerHTML = '<div class="empty-state-sm">暂无全局知识文档</div>';
            return;
        }
        box.innerHTML = docs.map(doc => {
            const fname = escHtml(doc.filename || '');
            const size = doc.size ? (doc.size / 1024).toFixed(1) + ' KB' : '';
            const mtime = doc.modified_at ? new Date(doc.modified_at * 1000).toLocaleString() : '';
            return `<div style="display:flex;align-items:center;justify-content:space-between;gap:12px;background:var(--bg-card);border:1px solid var(--border);border-radius:6px;padding:10px 14px;margin-bottom:6px;">
                <span style="font-size:14px;color:var(--text);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">📄 ${fname}</span>
                <span style="font-size:12px;color:var(--text-muted);flex-shrink:0;">${size}${mtime ? ' · ' + mtime : ''}</span>
            </div>`;
        }).join('');
    } catch (e) {
        box.innerHTML = `<div class="empty-state-sm" style="color:var(--error)">加载失败: ${escHtml(e.message)}</div>`;
    }
}

async function renderGlobalAssets() {
    const controls = createRenderActions();
    const grid = document.getElementById('globalAssetGrid');
    if (!grid) return;
    grid.innerHTML = '<div class="empty-state-sm" style="grid-column:1/-1">加载中...</div>';
    try {
        const d = await api('/art-assets?limit=100&offset=0');
        const assets = d.assets || [];
        if (!assets.length) {
            grid.innerHTML = '<div class="empty-state-sm" style="grid-column:1/-1">暂无全局资产</div>';
            return;
        }
        controls.mount(grid, assets.map(a => {
            const typeEmoji = {icon:'🔷',illustration:'🖼️',photo:'📷',sprite:'🎮',model:'📦',audio:'🎵',animation:'🎞️'}[a.type] || '📁';
            // 预览优先级：本地 G_ArtRes 文件（图片格式）→ source_url → emoji 兜底
            const IMG_FORMATS = ['svg','png','jpg','jpeg','webp','gif','bmp'];
            const fmt = (a.format || '').toLowerCase();
            const localUrl = (IMG_FORMATS.includes(fmt) && a.file_path)
                ? (window.artAssetsBase || '/art-res/') + a.file_path
                : '';
            const srcUrl = localUrl || (a.source_url || '').trim();
            const preview = srcUrl
                ? `<img src="${escHtml(srcUrl)}" style="width:100%;height:56px;object-fit:contain;border-radius:4px;background:var(--bg);" loading="lazy" ${controls.bind({error: (_event, img) => {
                    const icon = uiNode('span', '', typeEmoji); icon.style.fontSize = '28px'; img.replaceWith(icon);
                }})}>`
                : `<span style="font-size:28px;">${typeEmoji}</span>`;
            const tags = (a.tags || []).slice(0, 2).join(' ');
            return `<div style="background:var(--bg-elevated);border:1px solid var(--border);border-radius:6px;padding:8px;cursor:pointer;text-align:center;" ${controls.click(() => copyArtAssetPath(a.file_path || '',a.id))} title="${escHtml(a.name)}">
                <div style="height:56px;display:flex;align-items:center;justify-content:center;overflow:hidden;">${preview}</div>
                <div style="font-size:11px;margin-top:4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:var(--text);">${escHtml(a.name)}</div>
                <div style="font-size:10px;color:var(--text-muted);">${escHtml(a.source || '')} ${escHtml(tags)}</div>
            </div>`;
        }).join(''));
    } catch (e) {
        grid.innerHTML = `<div class="empty-state-sm" style="grid-column:1/-1;color:var(--error)">加载失败: ${escHtml(e.message)}</div>`;
    }
}

async function renderGlobalAgents() {
    const box = document.getElementById('globalAgentList');
    if (!box) return;
    box.innerHTML = '<div class="empty-state-sm">加载中...</div>';
    try {
        const d = await api('/agents');
        const agents = d.agents || [];
        if (!agents.length) {
            box.innerHTML = '<div class="empty-state-sm">暂无 Agent</div>';
            return;
        }
        box.innerHTML = agents.map(a => {
            const icon = a.icon || '🤖';
            const role = escHtml(a.role || '');
            const actionCount = (a.actions || []).length;
            const status = a.status || 'idle';
            const statusColor = status === 'running' ? 'var(--success)' : (status === 'error' ? 'var(--danger)' : 'var(--text-muted)');
            return `<div style="display:flex;align-items:center;gap:12px;background:var(--bg-card);border:1px solid var(--border);border-radius:6px;padding:10px 14px;margin-bottom:6px;">
                <span style="font-size:20px;">${icon}</span>
                <div style="flex:1;min-width:0;">
                    <div style="font-size:14px;color:var(--text);">${escHtml(a.name || '')}</div>
                    <div style="font-size:12px;color:var(--text-muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${role}</div>
                </div>
                <span style="font-size:11px;color:var(--text-muted);flex-shrink:0;">${actionCount} actions</span>
                <span style="font-size:11px;color:${statusColor};flex-shrink:0;">● ${escHtml(status)}</span>
            </div>`;
        }).join('');
    } catch (e) {
        box.innerHTML = `<div class="empty-state-sm" style="color:var(--error)">加载失败: ${escHtml(e.message)}</div>`;
    }
}

// ==================== 资产库 ====================
let _assetOffset = 0;
const _assetPageSize = 40;

async function loadArtAssetsStats() {
    try {
        const d = await requestRaw(`${API}/art-assets/stats`).then(r => r.json());
        const bar = document.getElementById('assetStatsBar');
        if (!bar) return;
        const byType = (d.by_type || []).map(t => `${t.type} ${t.cnt}`).join(' · ');
        bar.textContent = `共 ${d.total || 0} 条资产  |  ${byType}`;
    } catch {}
}

async function searchArtAssets(reset = true) {
    const controls = createRenderActions();
    if (reset) _assetOffset = 0;
    const q      = document.getElementById('assetSearchQ')?.value.trim() || '';
    const type   = document.getElementById('assetTypeFilter')?.value || '';
    const source = document.getElementById('assetSourceFilter')?.value || '';
    const grid   = document.getElementById('assetListGrid');
    const pager  = document.getElementById('assetListPager');
    if (!grid) return;

    try {
        let url = `${API}/art-assets?limit=${_assetPageSize}&offset=${_assetOffset}`;
        if (q)      url += `&q=${encodeURIComponent(q)}`;
        if (type)   url += `&type=${encodeURIComponent(type)}`;
        if (source) url += `&source=${encodeURIComponent(source)}`;
        const d = await requestRaw(url).then(r => r.json());
        const assets = d.assets || [];
        const total  = d.total || 0;

        if (_assetOffset === 0) grid.innerHTML = '';

        if (assets.length === 0 && _assetOffset === 0) {
            grid.innerHTML = '<div style="grid-column:1/-1;text-align:center;color:var(--text-muted);padding:24px;">未找到资产</div>';
        } else {
            controls.append(grid, assets.map(a => {
                const ext = (a.file_path || '').split('.').pop().toLowerCase();
                const IMG_EXTS = ['svg','png','jpg','jpeg','webp','gif','bmp'];
                const preview = IMG_EXTS.includes(ext) && a.file_path
                    ? `<img src="${encodeURI((window.artAssetsBase||'/art-res/')+a.file_path)}" style="width:48px;height:48px;object-fit:contain;" loading="lazy" ${controls.bind({error: (_event, img) => { img.style.display = 'none'; }})}>`
                    : `<span style="font-size:28px;">${{icon:'🔷',illustration:'🖼️',photo:'📷',sprite:'🎮',model:'📦',audio:'🎵',animation:'🎞️'}[a.type]||'📁'}</span>`;
                const tags = (a.tags||[]).slice(0,2).join(' ');
                return `<div style="background:var(--bg-elevated);border:1px solid var(--border);border-radius:6px;padding:8px;cursor:pointer;text-align:center;" ${controls.click(() => copyArtAssetPath(a.file_path||'',a.id))} title="${escHtml(a.name)}">
                    <div style="height:52px;display:flex;align-items:center;justify-content:center;">${preview}</div>
                    <div style="font-size:11px;margin-top:4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:var(--text);">${escHtml(a.name)}</div>
                    <div style="font-size:10px;color:var(--text-muted);">${escHtml(a.source||'')} ${escHtml(tags)}</div>
                </div>`;
            }).join(''));
        }

        if (pager) {
            const shown = Math.min(_assetOffset + _assetPageSize, total);
            controls.mount(pager, total > shown
                ? `显示 ${shown}/${total} 条 <button class="btn btn-sm" ${controls.click(() => { _assetOffset+=_assetPageSize; searchArtAssets(false); })}>加载更多</button>`
                : `共 ${total} 条`);
        }
    } catch (e) {
        if (grid) grid.innerHTML = `<div style="grid-column:1/-1;color:var(--danger);padding:12px;">加载失败: ${escHtml(e.message)}</div>`;
    }
}

async function copyArtAssetPath(path, id) {
    if (!path) return;
    try {
        await navigator.clipboard.writeText(path);
        showToast(`已复制路径: ${path.split('/').pop()}`, 'success');
        // 标记使用
        requestRaw(`${API}/art-assets/${id}/use`, { method: 'POST' }).catch(() => {});
    } catch { showToast('复制失败', 'error'); }
}

// ==================== Agent 配置页内部 Tab 切换 ====================

/** 切换 Agent 配置页内部 Tab（Agent / MCP / Skills） */
/** 切换一个页面内的 inner-tab。
 *
 *  必须按 root 限定查询范围 —— .inner-tab 这个类现在有两个页面在用
 *  （「Agent / 扩展」和「套件与插件」），全局 querySelectorAll 会把另一页的
 *  标签也一起取消激活，回去时panel全是灰的。 */
function _switchInnerTab(rootId, panelPrefix, inner) {
    const root = document.getElementById(rootId);
    if (!root) return;
    root.querySelectorAll('.inner-tab').forEach(btn => {
        btn.classList.toggle('active', btn.dataset.innerTab === inner);
    });
    root.querySelectorAll('.inner-tab-panel').forEach(panel => {
        panel.classList.toggle('active', panel.id === `${panelPrefix}${inner}`);
    });
}

function switchAgentConfigTab(inner) {
    _switchInnerTab('tab-settings-agents', 'inner-panel-', inner);
    // 切换时懒加载一次（数据可能已在 switchTab 里加载过，这里做兜底）
    if (inner === 'mcp') loadMCPStatus();
    if (inner === 'skills') loadProjectSkills();
    if (inner === 'commands') loadProjectCommands();
    if (inner === 'rules') loadProjectRules();
    if (inner === 'hooks') loadProjectHooks();
    if (inner === 'openspec') { loadOpenSpecStatus(); loadOpenSpecDashboard(); }
    // packs 已移到「套件与插件」页（switchBundleTab）
    // traits 已移到「系统设置」modal（showSystemSettingsModal('traits')）
}

export {
    _applyChatPanelTitle,
    _chatLoadStale,
    _chatLoadStart,
    _chatMessagesHasContent,
    _clearChatPanelSessionTitle,
    _looksLikeFsPath,
    _markChatRendered,
    _reloadChatForCurrentMode,
    _switchInnerTab,
    _updateChatPanelForContext,
    _withChatReloadSuppressed,
    searchArtAssets,
    showProjectDetail,
    showProjectList,
    switchAgentConfigTab,
    switchGlobalPanel,
    switchTab,
    toggleGlobalSidebar,
};
