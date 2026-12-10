import { chineseToPinyin, generateLocalPath } from '../app.js';
import { closeModal, openModal, showToast, toggleLogPanel } from './agents.js';
import { api } from './api.js';
import { _absPathForOpenTab, _openUrlInSystemBrowser, _webTabTitle, citeDocumentToChat } from './chat-files.js';
import {
    _destroyAllSplitPanes, _syncTopbarChatToggle, _updateFullscreenProjectLabel,
    toggleChatPanel,
} from './chat-panel.js';
import { _refreshTasksPanel, _restoreTasksPanelWidth, _syncTasksHostBtn } from './chat-thinking.js';
import { createRenderActions, uiNode } from './dom/list-controls.js';
import { bindSidePanelResizer } from './dom/side-panel-resizer.js';
import { escapeHtml } from './dom/text.js';
import { isVideoFile, mountVideoPreview } from './dom/video-preview.js';
import { _esEvictPane, _esInitImageViewer, _mountExternalSessionsPane } from './external-sessions.js';
import { _chatMessagesHasContent, _reloadChatForCurrentMode, switchTab } from './navigation.js';
import { kbBrowseNavHtml } from './settings.js';
import { builtinPreviewHref } from './preview-url.js';
import { chatState, externalSessionsState, projectState, repoState, ticketState } from './state.js';
import { _clearDockedDrawerReserve, _restoreTicketDrawerScroll, _saveTicketDrawerScroll } from './ticket-artifacts.js';
import { _highlightMdCode, _renderMdDocument, mountModelPreview, viewRepoFile } from './workspace-files.js';

// ==================== ADS Shell（界面壳层）====================
// 方案：docs/20260806_01_ADS界面壳层与面板统一方案.md
// S 侧栏 | C 主舞台 | D 右栏（工单/对话 Tab+一键分屏）| E 底栏日志

const adsShell = (() => {
    const KEYS = {
        sidebarCollapsed: 'ads.shell.sidebarCollapsed',
        rightOpen: 'ads.shell.rightOpen',
        rightMode: 'ads.shell.rightMode',
        rightTab: 'ads.shell.rightTab',
        rightWidth: 'ads.shell.rightWidth',
        splitRatio: 'ads.shell.rightSplitRatio',
        bottomCollapsed: 'ads.shell.bottomCollapsed',
        // 每个项目打开的文件 Tab（按项目 id 存，刷新 / 重进项目时恢复）
        mainTabs: (projectId) => `ads.shell.mainTabs.${projectId}`,
        // 兼容旧键
        legacySidebar: 'project_sidebar_collapsed',
    };

    const state = {
        mounted: false,
        rightOpen: false,
        rightMode: 'tab', // 'tab' | 'split'
        rightTab: 'chat', // 'ticket' | 'chat'
        rightWidth: 520,
        splitRatio: 0.5,
        activeTicketId: null,
        // C 主舞台工作区
        currentPage: 'board',
        mainTabs: [],          // { id, type:'file'|'diff'|'knowledge'|'tasks', title, path, ticketId?, docId? }
        mainActiveId: null,    // null = 显示页面；否则显示文档 Tab
    };

    const _PAGE_LABELS = {
        board: '看板', canvas: '画布', 'ticket-list': '列表', 'ticket-graph': '关系图',
        requirements: '需求', flow: '流程', roadmap: 'Roadmap', bugs: 'BUG',
        repo: '仓库', stats: '统计', cicd: '交付', agents: 'Agent',
        logs: '日志', automation: '自动化',
        'settings-general': '基本信息', 'settings-repo': '仓库配置',
        'settings-sop': 'SOP', 'settings-agents': 'Agent/扩展', bundles: '套件与插件',
        'settings-knowledge': '知识库', 'settings-assets': '资产库',
        'settings-danger': '高级设置',
        'external-sessions': '外部会话',
    };

    function _lsGet(key, fallback = null) {
        try {
            const v = localStorage.getItem(key);
            return v === null ? fallback : v;
        } catch {
            return fallback;
        }
    }
    function _lsSet(key, val) {
        try { localStorage.setItem(key, String(val)); } catch {}
    }

    // ---- 主舞台文件 Tab 持久化（每个项目一份，刷新 / 重进项目后恢复） ----
    let _mainTabsSuspended = 0;   // >0 时不写：离开项目会清空内存里的 Tab，不能把存档也清掉
    let _mainTabsSaved = '';      // 上次写入的串，内容没变就不重复写

    function _saveMainTabs() {
        const projectId = projectState.currentProjectId;
        if (_mainTabsSuspended || !projectId) return;
        // 只存文件 Tab；行号高亮锚点等一次性状态不存
        const files = state.mainTabs
            .filter(t => t.type === 'file' && t.path)
            .map(t => ({ path: t.path, repoKey: t.repoKey || '', workspaceRootId: t.workspaceRootId || '' }))
            .slice(0, 30);
        const active = state.mainTabs.find(t => t.id === state.mainActiveId);
        const payload = JSON.stringify({
            tabs: files,
            active: (active && active.type === 'file' && active.path) ? active.path : '',
        });
        if (payload === _mainTabsSaved) return;
        _mainTabsSaved = payload;
        _lsSet(KEYS.mainTabs(projectId), payload);
    }

    function _restoreMainTabs() {
        const projectId = projectState.currentProjectId;
        // 重进同一项目时内存里还留着 Tab，不能重复开
        if (!projectId || state.mainTabs.length) return;
        let saved;
        try { saved = JSON.parse(_lsGet(KEYS.mainTabs(projectId), 'null')); } catch { saved = null; }
        if (!saved || !Array.isArray(saved.tabs) || !saved.tabs.length) return;
        _mainTabsSuspended++;
        try {
            let activeId = null;
            for (const t of saved.tabs) {
                if (!t || !t.path) continue;
                const id = openMain(
                    { type: 'file', path: t.path, repoKey: t.repoKey || '', workspaceRootId: t.workspaceRootId || '' },
                    { activate: false },
                );
                if (!id) continue;
                if (t.path === saved.active) activeId = id;
            }
            // active 为空表示离开时停在页面（看板 / 仓库等）而不是某个文件 Tab：恢复时也不切进文件
            return activeId;
        } finally {
            _mainTabsSuspended--;
        }
    }

    function _layout() {
        return document.querySelector('#projectPage .project-layout');
    }

    function init() {
        document.addEventListener('keydown', findInActiveTab);
        // 恢复偏好
        const legacy = _lsGet(KEYS.legacySidebar);
        const collapsed = (_lsGet(KEYS.sidebarCollapsed, legacy) === '1');
        setSidebarCollapsed(collapsed);

        state.rightWidth = parseInt(_lsGet(KEYS.rightWidth, '520'), 10) || 520;
        state.splitRatio = Math.min(0.8, Math.max(0.2, parseFloat(_lsGet(KEYS.splitRatio, '0.5')) || 0.5));
        state.rightMode = _lsGet(KEYS.rightMode, 'tab') === 'split' ? 'split' : 'tab';
        state.rightTab = _lsGet(KEYS.rightTab, 'chat') === 'ticket' ? 'ticket' : 'chat';

        _initRightResizer();
        _initSplitResizer();

        // 底栏默认收起（方案建议）
        if (_lsGet(KEYS.bottomCollapsed, '1') === '1') {
            const panel = document.getElementById('logPanel');
            if (panel && !panel.classList.contains('collapsed')) {
                try { toggleLogPanel(); } catch {}
            }
        }
    }

    function enterProject() {
        document.body.classList.add('shell-project');
        // 退出全屏：不要走 toggleChatFullscreen 的 exit 分支（会 showProjectList/Detail 搅乱壳层）
        if (typeof chatState.chatFullscreen !== 'undefined' && (chatState.chatFullscreen || document.body.classList.contains('chat-fullscreen'))) {
            chatState.chatFullscreen = false;
            document.body.classList.remove('chat-fullscreen', 'chat-split');
            try {
                document.querySelector('.top-bar')?.style.removeProperty('display');
                const mb = document.getElementById('metricsBar');
                if (mb) {
                    mb.style.removeProperty('top');
                    mb.style.removeProperty('z-index');
                }
            } catch {}
            const fsBtn = document.getElementById('chatFullscreenBtn');
            if (fsBtn) { fsBtn.textContent = '⛶'; fsBtn.title = '全屏'; }
            const splitBtn = document.getElementById('chatSplitBtn');
            if (splitBtn) splitBtn.style.display = 'none';
            try { _destroyAllSplitPanes(); } catch {}
            try { _updateFullscreenProjectLabel(); } catch {}
        }
        if (typeof ticketState.ticketFullscreen !== 'undefined' && (ticketState.ticketFullscreen || document.body.classList.contains('ticket-fullscreen'))) {
            ticketState.ticketFullscreen = false;
            document.body.classList.remove('ticket-fullscreen');
            const tfsBtn = document.getElementById('drawerFullscreenBtn');
            if (tfsBtn) { tfsBtn.textContent = '⛶'; tfsBtn.title = '全屏'; }
        }
        _mountPanels();
        // 进入项目默认不打开右栏（点工单/AI 再开）；若用户上次离开时开着可恢复
        const preferOpen = _lsGet(KEYS.rightOpen, '0') === '1';
        if (preferOpen) {
            openRight({ tab: state.rightTab, split: state.rightMode === 'split' });
        } else {
            closeRight({ persist: false });
        }
        // 上次在这个项目里打开的文件 Tab
        _mainTabsSaved = '';
        const restoredActiveId = _restoreMainTabs();
        if (restoredActiveId) {
            activateMainTab(restoredActiveId);
        } else {
            _renderMainWorkspace();
        }
        _applySidebarToLayout();
        _syncRightToggleBtns();
        // 等标题栏渲染后再挂展开钮
        requestAnimationFrame(() => {
            if (_layout()?.classList.contains('sidebar-collapsed')) {
                _syncSidebarToggleInTitle(true);
            }
        });
    }

    function leaveProject() {
        closeRight({ persist: true });
        // 清的是内存里的 Tab，localStorage 里那份要留给下次进项目用
        _mainTabsSuspended++;
        try { closeAllMainTabs(); } finally { _mainTabsSuspended--; }
        _unmountPanels();
        document.body.classList.remove('shell-project', 'shell-right-split');
        const bar = document.getElementById('mainWsTabBar');
        if (bar) bar.style.display = 'none';
        document.querySelector('.content-area')?.classList.remove('ws-tabbar-active', 'ws-doc-active');
        const layout = _layout();
        if (layout) {
            layout.classList.remove('right-open', 'right-split');
            layout.style.removeProperty('--ads-right-width');
        }
        // 清掉历史 Dock 占位
        _clearDockedDrawerReserve();
    }

    function _mountPanels() {
        const ticketPane = document.getElementById('rwTicketPane');
        const chatPane = document.getElementById('rwChatPane');
        const drawer = document.getElementById('ticketDrawer');
        const chat = document.getElementById('chatPanel');
        const overlay = document.getElementById('drawerOverlay');
        const ticketReallyFullscreen = (typeof ticketState.ticketFullscreen !== 'undefined' && ticketState.ticketFullscreen)
            && document.body.classList.contains('ticket-fullscreen');
        const savedTicketScroll = (typeof _saveTicketDrawerScroll === 'function') ? _saveTicketDrawerScroll() : 0;
        if (ticketReallyFullscreen) {
            if (drawer && drawer.parentElement !== document.body) {
                document.body.appendChild(drawer);
            }
        } else {
            if (typeof ticketState.ticketFullscreen !== 'undefined' && ticketState.ticketFullscreen) ticketState.ticketFullscreen = false;
            if (ticketPane && drawer && drawer.parentElement !== ticketPane) {
                ticketPane.appendChild(drawer);
                drawer.classList.add('active', 'docked');
                drawer.classList.remove('shell-floating');
            }
        }
        if (typeof _restoreTicketDrawerScroll === 'function') _restoreTicketDrawerScroll(savedTicketScroll);
        // 全屏中不要把 chat 装回 layout（会被藏掉）。
        // 判定必须"旗标 + body 类名"双确认：任何一条路径只清了其中一边，
        // chat 就会以 fixed 浮层挂在 body 上（body.chat-open .chat-panel 是 display:flex），
        // 右栏恢复时主工作区上飘着一块聊天气泡、pane 里是空的 —— 看起来像"恢复不了/卡死"。
        const chatReallyFullscreen = (typeof chatState.chatFullscreen !== 'undefined' && chatState.chatFullscreen)
            && document.body.classList.contains('chat-fullscreen');
        if (chatReallyFullscreen) {
            if (chat && chat.parentElement !== document.body) {
                document.body.appendChild(chat);
            }
        } else {
            if (typeof chatState.chatFullscreen !== 'undefined' && chatState.chatFullscreen) chatState.chatFullscreen = false;
            if (chatPane && chat && chat.parentElement !== chatPane) {
                chatPane.appendChild(chat);
            }
        }
        if (overlay) overlay.classList.remove('active');
        state.mounted = true;
    }

    /** 全屏结束后把 chat 挂回右侧工作台 */
    function remountChatToWorkbench() {
        if (typeof chatState.chatFullscreen !== 'undefined' && chatState.chatFullscreen) return;
        if (!document.body.classList.contains('shell-project')) return;
        const chatPane = document.getElementById('rwChatPane');
        const chat = document.getElementById('chatPanel');
        if (chatPane && chat && chat.parentElement !== chatPane) {
            chatPane.appendChild(chat);
        }
    }

    /** 全屏结束后把工单抽屉挂回右侧工作台 */
    function remountTicketToWorkbench() {
        if (typeof ticketState.ticketFullscreen !== 'undefined' && ticketState.ticketFullscreen) return;
        if (!document.body.classList.contains('shell-project')) return;
        const saved = (typeof _saveTicketDrawerScroll === 'function') ? _saveTicketDrawerScroll() : 0;
        const ticketPane = document.getElementById('rwTicketPane');
        const drawer = document.getElementById('ticketDrawer');
        if (ticketPane && drawer && drawer.parentElement !== ticketPane) {
            ticketPane.appendChild(drawer);
            drawer.classList.add('active', 'docked');
            drawer.classList.remove('shell-floating');
        }
        if (typeof _restoreTicketDrawerScroll === 'function') _restoreTicketDrawerScroll(saved);
    }

    function _unmountPanels() {
        const drawer = document.getElementById('ticketDrawer');
        const chat = document.getElementById('chatPanel');
        const overlay = document.getElementById('drawerOverlay');
        // 抽屉放回 body（在 overlay 后）
        if (drawer && overlay && drawer.parentElement !== document.body) {
            overlay.insertAdjacentElement('afterend', drawer);
            drawer.classList.remove('active', 'docked');
        } else if (drawer && drawer.parentElement !== document.body) {
            document.body.appendChild(drawer);
            drawer.classList.remove('active', 'docked');
        }
        if (chat && chat.parentElement !== document.body) {
            document.body.appendChild(chat);
        }
        state.mounted = false;
    }

    function setSidebarCollapsed(collapsed) {
        const layout = _layout();
        const btn = document.getElementById('sidebarToggleBtn');
        const btnTitle = document.getElementById('sidebarToggleInTitle');
        if (layout) layout.classList.toggle('sidebar-collapsed', !!collapsed);
        const title = collapsed ? '打开侧栏' : '收起侧栏';
        for (const b of [btn, btnTitle]) {
            if (!b) continue;
            b.title = title;
            b.setAttribute('aria-label', title);
            b.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
        }
        _lsSet(KEYS.sidebarCollapsed, collapsed ? '1' : '0');
        _lsSet(KEYS.legacySidebar, collapsed ? '1' : '0');
        _syncSidebarToggleInTitle(!!collapsed);
    }

    /** 收起时把展开钮挂到主舞台标题栏（常驻）；展开时收回 park */
    function _syncSidebarToggleInTitle(collapsed) {
        const btn = document.getElementById('sidebarToggleInTitle');
        const park = document.getElementById('sidebarTogglePark');
        if (!btn || !park) return;
        if (!collapsed) {
            park.appendChild(btn);
            return;
        }
        const tabBar = document.getElementById('mainWsTabBar');
        // 壳层标题栏常驻（无文件也显示），展开钮始终挂顶栏
        if (tabBar && document.body.classList.contains('shell-project')) {
            if (tabBar.style.display === 'none') tabBar.style.display = 'flex';
            tabBar.insertBefore(btn, tabBar.firstChild);
            return;
        }
        const active = document.querySelector('.content-area > .tab-content.active:not(.ws-hidden)');
        const header = active?.querySelector('.board-header, .page-header, .settings-page-header');
        if (header) {
            const heading = header.querySelector('h1, h2');
            if (heading) header.insertBefore(btn, heading);
            else header.insertBefore(btn, header.firstChild);
        } else {
            park.appendChild(btn);
        }
    }

    function toggleSidebar() {
        const layout = _layout();
        if (!layout) return;
        setSidebarCollapsed(!layout.classList.contains('sidebar-collapsed'));
    }

    function _applySidebarToLayout() {
        const collapsed = _lsGet(KEYS.sidebarCollapsed, _lsGet(KEYS.legacySidebar, '0')) === '1';
        setSidebarCollapsed(collapsed);
    }

    function openRight(opts = {}) {
        if (!document.body.classList.contains('shell-project')) {
            // 非项目壳层：退化到旧行为
            if (opts.tab === 'chat' && !chatState.chatPanelOpen) toggleChatPanel();
            return;
        }
        _mountPanels();
        if (opts.ticketId) state.activeTicketId = opts.ticketId;
        if (opts.tab === 'ticket' || opts.tab === 'chat') state.rightTab = opts.tab;
        if (opts.split === true) state.rightMode = 'split';
        if (opts.split === false) state.rightMode = 'tab';

        state.rightOpen = true;
        const layout = _layout();
        if (layout) {
            layout.classList.add('right-open');
            layout.style.setProperty('--ads-right-width', state.rightWidth + 'px');
        }
        _renderRightMode();
        _syncChatOpenFlag(true);
        _syncRightToggleBtns();
        _lsSet(KEYS.rightOpen, '1');
        _lsSet(KEYS.rightTab, state.rightTab);
        _lsSet(KEYS.rightMode, state.rightMode);

        // 打开对话时确保模式栏可见；仅在消息区为空时才加载历史（避免全屏切换冲掉确认卡）
        if (state.rightTab === 'chat' || state.rightMode === 'split') {
            const modeBar = document.getElementById('chatModeBar');
            const modeBtn = document.getElementById('chatModeBtn');
            if (modeBar) modeBar.style.display = '';
            if (modeBtn) modeBtn.style.display = '';
            // 推迟到下一帧再触发历史加载，确保右侧面板和右上角开关按钮先完成渲染，不被同步 DOM 构建卡住
            requestAnimationFrame(() => {
                setTimeout(() => {
                    if (typeof _reloadChatForCurrentMode === 'function'
                        && typeof _chatMessagesHasContent === 'function' && !_chatMessagesHasContent()
                        && !(typeof chatState.chatSending !== 'undefined' && chatState.chatSending)
                        && !(typeof chatState.streamAbortController !== 'undefined' && chatState.streamAbortController)) {
                        _reloadChatForCurrentMode();
                    }
                }, 0);
            });
        }
    }

    function closeRight(opts = {}) {
        const persist = opts.persist !== false;
        state.rightOpen = false;
        state.rightMode = 'tab';
        const layout = _layout();
        if (layout) {
            layout.classList.remove('right-open', 'right-split');
        }
        document.body.classList.remove('shell-right-split');
        _syncChatOpenFlag(false);
        _clearDockedDrawerReserve();
        // 抽屉在壳层内保持挂载，但不显示（工作台已关）
        const drawer = document.getElementById('ticketDrawer');
        if (drawer && !state.mounted) drawer.classList.remove('active');
        const overlay = document.getElementById('drawerOverlay');
        if (overlay) overlay.classList.remove('active');
        if (persist) {
            _lsSet(KEYS.rightOpen, '0');
            _lsSet(KEYS.rightMode, 'tab');
        }
        const splitBtn = document.getElementById('rwSplitBtn');
        if (splitBtn) {
            splitBtn.classList.remove('active');
            splitBtn.title = '一键分屏：工单 | 对话';
        }
        _syncRightToggleBtns();
    }

    function setRightTab(tab) {
        if (tab !== 'ticket' && tab !== 'chat') return;
        const savedTicketScroll = (typeof _saveTicketDrawerScroll === 'function') ? _saveTicketDrawerScroll() : 0;
        state.rightTab = tab;
        if (!state.rightOpen) {
            openRight({ tab });
            if (typeof _restoreTicketDrawerScroll === 'function') _restoreTicketDrawerScroll(savedTicketScroll);
            return;
        }
        if (state.rightMode === 'split') {
            // 分屏下切换 Tab = 聚焦对应半边（高亮）
            _highlightSplitFocus(tab);
        } else {
            _renderRightMode();
        }
        if (typeof _restoreTicketDrawerScroll === 'function') _restoreTicketDrawerScroll(savedTicketScroll);
        _lsSet(KEYS.rightTab, tab);
        if (tab === 'chat') {
            _syncChatOpenFlag(true);
            if (typeof _reloadChatForCurrentMode === 'function'
                && typeof _chatMessagesHasContent === 'function' && !_chatMessagesHasContent()
                && !(typeof chatState.chatSending !== 'undefined' && chatState.chatSending)
                && !(typeof chatState.streamAbortController !== 'undefined' && chatState.streamAbortController)) {
                _reloadChatForCurrentMode();
            }
        }
    }

    /**
     * 显示/隐藏右侧面板。标题栏那个常驻按钮和面板工具栏里的那个都走这里。
     *
     * 为什么不是直接 closeRight()：closeRight 只管关，关掉之后面板连同它自己的
     * 关闭按钮一起消失，用户再想开只能去点工单/AI —— 而那两个入口会顺带切 Tab、
     * 加载历史。这里要的是纯粹的"收起/展开"，恢复上次的 Tab 和分屏状态。
     */
    function toggleRight() {
        if (state.rightOpen) {
            closeRight({ persist: true });
        } else {
            openRight({
                tab: state.rightTab || 'ticket',
                split: state.rightMode === 'split',
            });
        }
        _syncRightToggleBtns();
    }

    /** 两个位置的开关共用一套状态（面板开着时标题栏那个由 CSS 隐藏） */
    function _syncRightToggleBtns() {
        const open = !!state.rightOpen;
        for (const id of ['mainWsRightToggle', 'rwToggleBtn']) {
            const btn = document.getElementById(id);
            if (!btn) continue;
            btn.classList.toggle('active', open);
            btn.setAttribute('aria-expanded', open ? 'true' : 'false');
            const label = open ? '隐藏右侧面板' : '显示右侧面板';
            btn.title = label;
            btn.setAttribute('aria-label', label);
        }
    }

    function toggleRightSplit() {
        const savedTicketScroll = (typeof _saveTicketDrawerScroll === 'function') ? _saveTicketDrawerScroll() : 0;
        if (!state.rightOpen) {
            openRight({ tab: state.rightTab || 'ticket', split: true });
            if (typeof _restoreTicketDrawerScroll === 'function') _restoreTicketDrawerScroll(savedTicketScroll);
            return;
        }
        state.rightMode = state.rightMode === 'split' ? 'tab' : 'split';
        _renderRightMode();
        _lsSet(KEYS.rightMode, state.rightMode);
        if (typeof _restoreTicketDrawerScroll === 'function') _restoreTicketDrawerScroll(savedTicketScroll);
    }

    function setRightMode(mode) {
        state.rightMode = mode === 'split' ? 'split' : 'tab';
        if (state.rightOpen) _renderRightMode();
        _lsSet(KEYS.rightMode, state.rightMode);
    }

    function _renderRightMode() {
        const layout = _layout();
        if (!layout) return;
        const split = state.rightMode === 'split';
        layout.classList.toggle('right-split', split);
        document.body.classList.toggle('shell-right-split', split);

        const ticketPane = document.getElementById('rwTicketPane');
        const chatPane = document.getElementById('rwChatPane');
        const tabTicket = document.getElementById('rwTabTicket');
        const tabChat = document.getElementById('rwTabChat');
        const splitBtn = document.getElementById('rwSplitBtn');

        if (split) {
            const left = state.splitRatio;
            const right = Math.max(0.05, 1 - left);
            layout.style.setProperty('--rw-split-left', String(left));
            layout.style.setProperty('--rw-split-right', String(right));
            ticketPane?.classList.add('active-pane');
            chatPane?.classList.add('active-pane');
            tabTicket?.classList.add('active');
            tabChat?.classList.add('active');
            if (splitBtn) {
                splitBtn.classList.add('active');
                splitBtn.title = '合并为单页签';
            }
            _syncChatOpenFlag(true);
        } else {
            layout.style.removeProperty('--rw-split-left');
            layout.style.removeProperty('--rw-split-right');
            const isTicket = state.rightTab === 'ticket';
            ticketPane?.classList.toggle('active-pane', isTicket);
            chatPane?.classList.toggle('active-pane', !isTicket);
            tabTicket?.classList.toggle('active', isTicket);
            tabChat?.classList.toggle('active', !isTicket);
            if (splitBtn) {
                splitBtn.classList.remove('active');
                splitBtn.title = '一键分屏：工单 | 对话';
            }
            // 仅对话页签可见时点亮顶栏 AI 按钮
            _syncChatOpenFlag(!isTicket);
        }
    }

    function _highlightSplitFocus(tab) {
        const tabTicket = document.getElementById('rwTabTicket');
        const tabChat = document.getElementById('rwTabChat');
        tabTicket?.classList.toggle('active', tab === 'ticket');
        tabChat?.classList.toggle('active', tab === 'chat');
        state.rightTab = tab;
    }

    function _syncChatOpenFlag(open) {
        chatState.chatPanelOpen = !!open || chatState.chatFullscreen;
        if (chatState.chatPanelOpen) {
            document.body.classList.add('chat-open');
        } else {
            // 壳层项目页：右栏关则去掉 chat-open（不再靠 margin 腾位）
            document.body.classList.remove('chat-open');
        }
        // 顶栏那个开关在项目内被 CSS 藏着，但状态要跟上——退回列表页时它会露出来
        try { _syncTopbarChatToggle(); } catch {}
    }

    function _initRightResizer() {
        const layout = _layout();
        const mainPanes = () => document.querySelectorAll('#projectPage .main-ws-pane-body');
        bindSidePanelResizer(document.getElementById('rwWidthResizer'), document.getElementById('rightWorkbench'), 360,
            width => {
                state.rightWidth = width;
                // 自定义属性会继承给整棵子树，逐帧写等于让几万个节点重算样式。
                // 拖动期间直接写不可继承的 grid 列，松手（onCommit）再还原成 --ads-right-width。
                if (!layout.style.gridTemplateColumns) {
                    // 主舞台内容（全量渲染的代码行 / iframe）按拖动前的宽度冻结，不逐帧重排，见 workspace.css。
                    mainPanes().forEach(pane => {
                        if (!pane.clientWidth) return;
                        pane.classList.add('ws-width-frozen');
                        pane.style.setProperty('--ads-pane-freeze-width', pane.clientWidth + 'px');
                    });
                }
                const sidebar = layout.classList.contains('sidebar-collapsed') ? '0px' : 'var(--sidebar-width)';
                layout.style.gridTemplateColumns = `${sidebar} minmax(0, 1fr) ${width}px`;
            },
            () => {
                layout.style.gridTemplateColumns = '';
                layout.style.setProperty('--ads-right-width', state.rightWidth + 'px');
                mainPanes().forEach(pane => {
                    pane.classList.remove('ws-width-frozen');
                    pane.style.removeProperty('--ads-pane-freeze-width');
                });
                _lsSet(KEYS.rightWidth, state.rightWidth);
            });
    }

    function _initSplitResizer() {
        const handle = document.getElementById('rwResizer');
        if (!handle || handle.dataset.bound) return;
        handle.dataset.bound = '1';
        const ticketPane = document.getElementById('rwTicketPane');
        const chatPane = document.getElementById('rwChatPane');
        // 两个面板的可用总宽只在两次拖动之间变（外栏宽度 / 窗口）：每轮开头量一次，
        // 外栏宽度变化时清掉，避免逐帧在写样式之后强制重排。
        let base = 0;
        new ResizeObserver(() => { base = 0; }).observe(document.getElementById('rwBody'));
        const splitBounds = () => {
            if (!base) base = ticketPane.getBoundingClientRect().width + chatPane.getBoundingClientRect().width;
            return { min: base * 0.2, max: base * 0.8 };
        };
        // --rw-split-* 写在 .project-layout 上会被整棵子树继承，逐帧写等于全页重算样式；
        // 拖动期间直接写两个面板的 flex，松手（onCommit）再还原成变量。
        bindSidePanelResizer(handle, ticketPane, 0,
            width => {
                if (!base) return;
                const ratio = width / base;
                state.splitRatio = ratio;
                ticketPane.style.flex = `${ratio} 1 0`;
                chatPane.style.flex = `${1 - ratio} 1 0`;
            },
            () => {
                ticketPane.style.flex = '';
                chatPane.style.flex = '';
                const layout = _layout();
                layout?.style.setProperty('--rw-split-left', String(state.splitRatio));
                layout?.style.setProperty('--rw-split-right', String(1 - state.splitRatio));
                _lsSet(KEYS.splitRatio, state.splitRatio);
                base = 0;
            },
            splitBounds);
    }

    function isProjectShell() {
        return document.body.classList.contains('shell-project');
    }

    // ── C 主舞台：页面 + 文档 Tabs ──────────────────────────

    function notifyPage(pageId) {
        state.currentPage = pageId || 'board';
        // 侧栏切页 = 回到页面视图（文档 Tab 保留可点回）
        state.mainActiveId = null;
        _renderMainWorkspace();
        // 切页后把展开钮挂到新页标题栏
        if (_layout()?.classList.contains('sidebar-collapsed')) {
            _syncSidebarToggleInTitle(true);
        }
    }

    function focusPage() {
        state.mainActiveId = null;
        _renderMainWorkspace();
        // 确保对应 page 内容可见
        const tabEl = document.getElementById(`tab-${state.currentPage}`);
        if (tabEl && !tabEl.classList.contains('active')) {
            if (typeof switchTab === 'function') switchTab(state.currentPage);
        }
    }

    function openMain(tab, opts = {}) {
        if (!tab || !tab.type) return null;
        if (tab.type !== 'knowledge' && !projectState.currentProjectId) {
            showToast('请先选择项目', 'warning');
            return null;
        }
        const activate = opts.activate !== false;
        let id;
        if (tab.type === 'file') {
            const path = (tab.path || '').replace(/\\/g, '/');
            if (!path) return null;
            // 非主仓库带 repoKey，避免和主仓库里同名相对路径抢同一个 Tab，
            // 也让加载时走 /repos/{key}/file 而不是只认 git_repo_path 的 /git/file。
            // 引擎目录等插件工作区根用 workspaceRootId，走 /workspace-roots/{id}/file。
            const workspaceRootId = tab.workspaceRootId || '';
            const repoKey = workspaceRootId ? '' : (tab.repoKey || '');
            id = workspaceRootId
                ? ('file:ws:' + workspaceRootId + ':' + path)
                : (repoKey ? ('file:' + repoKey + ':' + path) : ('file:' + path));
            let existing = state.mainTabs.find(t => t.id === id);
            if (!existing) {
                existing = {
                    id,
                    type: 'file',
                    path,
                    title: path.split('/').pop() || path,
                    preview: tab.preview !== false,
                    repoKey,
                    workspaceRootId,
                };
                state.mainTabs.push(existing);
            }
            existing.repoKey = repoKey;
            existing.workspaceRootId = workspaceRootId;
            existing.branch = tab.branch || '';
            // 行号锚点：每次 openMain 都刷新 —— 带范围则打开后滚动高亮（代码引用卡跳转），
            // 不带则清掉旧锚点，普通打开不受上次跳转影响
            existing.lineStart = tab.lineStart || 0;
            existing.lineEnd = tab.lineEnd || tab.lineStart || 0;
        } else if (tab.type === 'attachment') {
            const { projectId, attachment } = tab;
            if (projectId !== projectState.currentProjectId || !attachment?.name) return null;
            id = 'attachment:' + projectId + ':' + attachment.name;
            if (!state.mainTabs.some(t => t.id === id)) {
                state.mainTabs.push({ id, type: 'attachment', projectId, title: attachment.name,
                    path: attachment.path, textPreview: attachment.text_preview, scrollTop: 0 });
            }
        } else if (tab.type === 'diff') {
            const path = (tab.path || '').replace(/\\/g, '/');
            const ticketId = tab.ticketId || '';
            id = 'diff:' + (ticketId || '') + ':' + path;
            let existing = state.mainTabs.find(t => t.id === id);
            if (!existing) {
                existing = {
                    id,
                    type: 'diff',
                    path,
                    ticketId,
                    title: (path.split('/').pop() || 'diff') + ' ↔',
                };
                state.mainTabs.push(existing);
            }
        } else if (tab.type === 'knowledge') {
            const docId = tab.docId != null ? tab.docId : String(tab.id || '').replace(/^kb:/, '');
            if (docId === '' || docId == null) return null;
            id = 'kb:' + docId;
            let existing = state.mainTabs.find(t => t.id === id);
            if (!existing) {
                const title = tab.title || tab.filename || ('文档 #' + docId);
                existing = {
                    id,
                    type: 'knowledge',
                    docId: Number(docId),
                    title,
                    filename: tab.filename || '',
                    path: tab.path || ('知识库/' + title),
                };
                state.mainTabs.push(existing);
            } else if (tab.title) {
                existing.title = tab.title;
            }
        } else if (tab.type === 'tasks') {
            // 后台任务面板：全局只有一个（#tasksSidePanel 靠 id 被一堆函数直接引用），
            // 所以 id 写死，不按 ticketId 分身 —— 否则两个 Tab 抢同一个 DOM。
            id = 'tasks:panel';
            let existing = state.mainTabs.find(t => t.id === id);
            if (!existing) {
                existing = { id, type: 'tasks', title: '后台任务', path: '后台任务' };
                state.mainTabs.push(existing);
            }
            existing.ticketId = tab.ticketId || '';
        } else if (tab.type === 'external-sessions') {
            // 外部会话浏览器：也是单例 Tab，列表+详情都在面板内部切换。
            // 和 'tasks' 不同：这个面板每次挂载都重建 DOM（会话内容本来就是只读 API 快照，无状态可保）。
            // 标题故意和侧栏页面 pill（mainWsPageTab，文案也是"外部会话"）区分开——否则标题栏里
            // "页面标记"和"实际 Tab"两个 pill 文案完全一样，用户会以为重复开了两个 Tab。
            id = 'external-sessions:panel';
            let existing = state.mainTabs.find(t => t.id === id);
            if (!existing) {
                existing = { id, type: 'external-sessions', title: '外部会话', path: '外部会话' };
                state.mainTabs.push(existing);
            }
            // projectId 带过来，切项目后再点侧栏能跟上
            existing.projectId = tab.projectId || projectState.currentProjectId || '';
        } else if (tab.type === 'web') {
            // 网页 Tab：iframe 内嵌显示 URL（聊天里点超链接进来）。同 URL 复用同一个 Tab。
            const url = _normalizeWebUrl(tab.url || '');
            if (!url) return null;
            id = 'web:' + url;
            let existing = state.mainTabs.find(t => t.id === id || (t.type === 'web' && t.url === url));
            if (activate && existing?.url === url && _focusActivePreview(existing.id)) return existing.id;
            if (!existing) {
                existing = {
                    id,
                    type: 'web',
                    url,
                    title: tab.title || _webTabTitle(url),
                    path: url,
                    history: [url],
                    historyIdx: 0,
                };
                state.mainTabs.push(existing);
            } else {
                id = existing.id;
            }
        } else if (tab.type === 'image') {
            // 外部会话图片查看：一张图一个 Tab，应用内看大图（替代开新窗口）。
            // 标题不进 onclick 参数（escHtml 不转义引号，会话标题拼进 JS 字符串有注入风险），
            // 用 uuid 前 8 位当名字就够区分了。
            const uuid = tab.uuid || '';
            const sessionId = tab.sessionId || '';
            if (!uuid || !sessionId) return null;
            id = 'image:' + sessionId + ':' + uuid;
            let existing = state.mainTabs.find(t => t.id === id);
            if (!existing) {
                existing = {
                    id,
                    type: 'image',
                    sessionId,
                    uuid,
                    title: '图片 ' + uuid.slice(0, 8),
                    path: '外部会话图片',
                };
                state.mainTabs.push(existing);
            }
            existing.projectId = tab.projectId || projectState.currentProjectId || '';
            existing.provider = tab.provider || 'cursor';
        } else if (tab.type === 'page') {
            if (typeof switchTab === 'function') switchTab(tab.pageId);
            return tab.pageId;
        } else {
            return null;
        }
        if (activate) state.mainActiveId = id;
        _renderMainWorkspace();
        if (activate) _loadMainTabContent(id);
        return id;
    }

    function activateMainTab(id) {
        if (!state.mainTabs.some(t => t.id === id)) return;
        if (_focusActivePreview(id)) return;
        state.mainActiveId = id;
        _renderMainWorkspace();
        _loadMainTabContent(id);
    }

    function closeMainTab(id) {
        const idx = state.mainTabs.findIndex(t => t.id === id);
        if (idx < 0) return;
        // 外部会话面板关 Tab：把 DOM 和缓存一起清掉，重开走全新挂载重新拉数据
        if (id === 'external-sessions:panel') {
            const p = document.querySelector('.external-sessions-pane');
            if (p) p.remove();
            externalSessionsState.esPaneEl = null;
            externalSessionsState.esPaneProject = '';
        }
        state.mainTabs.splice(idx, 1);
        if (state.mainActiveId === id) {
            const next = state.mainTabs[idx] || state.mainTabs[idx - 1] || null;
            state.mainActiveId = next ? next.id : null;
        }
        _renderMainWorkspace();
        if (state.mainActiveId) _loadMainTabContent(state.mainActiveId);
    }

    function closeAllMainTabs() {
        const p = document.querySelector('.external-sessions-pane');
        if (p) p.remove();
        externalSessionsState.esPaneEl = null;
        externalSessionsState.esPaneProject = '';
        state.mainTabs = [];
        state.mainActiveId = null;
        _renderMainWorkspace();
    }

    function _focusActivePreview(id) {
        const frame = document.getElementById('mainWsWebFrame');
        if (state.mainActiveId !== id || !frame || !builtinPreviewHref(frame.src)) return false;
        frame.focus({ preventScroll: true });
        return true;
    }

    function _normalizeWebUrl(raw) {
        let s = String(raw || '').trim();
        if (!s) return '';
        const preview = builtinPreviewHref(s);
        if (preview) return preview;
        if (/^https?:\/\//i.test(s)) return s;
        if (/^(localhost|127\.\d+\.\d+\.\d+|0\.0\.0\.0|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+|172\.(1[6-9]|2\d|3[01])\.\d+\.\d+|\[::1\])(?::\d+)?(?:\/|$)/i.test(s)
            || /^[a-zA-Z0-9.-]+:\d+(?:\/|$)/.test(s)) {
            return builtinPreviewHref('http://' + s) || 'http://' + s;
        }
        return 'https://' + s;
    }

    function _syncWebNavButtons(tab) {
        const backBtn = document.getElementById('mainWsWebBack');
        const fwdBtn = document.getElementById('mainWsWebFwd');
        const hist = Array.isArray(tab?.history) ? tab.history : [];
        const idx = typeof tab?.historyIdx === 'number' ? tab.historyIdx : 0;
        if (backBtn) backBtn.disabled = idx <= 0;
        if (fwdBtn) fwdBtn.disabled = idx >= hist.length - 1;
    }

    function navigateWebTab(tabId, rawUrl, opts = {}) {
        const tab = state.mainTabs.find(t => t.id === tabId);
        if (!tab) return;
        const nextUrl = _normalizeWebUrl(rawUrl);
        if (!nextUrl) return;
        if (!Array.isArray(tab.history) || !tab.history.length) {
            tab.history = [tab.url || nextUrl];
            tab.historyIdx = 0;
        }
        if (opts.pushHistory !== false) {
            if (tab.history[tab.historyIdx] !== nextUrl) {
                tab.history = tab.history.slice(0, tab.historyIdx + 1);
                tab.history.push(nextUrl);
                tab.historyIdx = tab.history.length - 1;
            }
        }
        tab.url = nextUrl;
        tab.path = nextUrl;
        tab.title = _webTabTitle(nextUrl);

        const input = document.getElementById('mainWsWebUrlInput');
        if (input) {
            input.value = nextUrl;
            input.blur();
        }
        const frame = document.getElementById('mainWsWebFrame');
        if (frame) frame.src = nextUrl;
        document.getElementById('mainWsWebHint')?.toggleAttribute('hidden', !!builtinPreviewHref(nextUrl));
        _focusActivePreview(tabId);
        _syncWebNavButtons(tab);

        // 同步更新顶部 Tab 栏上的文字和 tooltip，不触发整块 host 重建
        const tabsEl = document.getElementById('mainWsTabs');
        if (tabsEl) {
            const idx = state.mainTabs.indexOf(tab);
            const btn = tabsEl.querySelectorAll('.main-ws-tab')[idx];
            if (btn) {
                btn.title = nextUrl;
                const lbl = btn.querySelector('.main-ws-tab-label');
                if (lbl) lbl.textContent = tab.title;
            }
        }
    }

    function stepWebTab(tabId, delta) {
        const tab = state.mainTabs.find(t => t.id === tabId);
        if (!tab || !Array.isArray(tab.history) || !tab.history.length) return;
        const nextIdx = (typeof tab.historyIdx === 'number' ? tab.historyIdx : 0) + delta;
        if (nextIdx < 0 || nextIdx >= tab.history.length) return;
        tab.historyIdx = nextIdx;
        navigateWebTab(tabId, tab.history[nextIdx], { pushHistory: false });
    }

    function onWebUrlKeydown(event, tabId, input = event.currentTarget) {
        const tab = state.mainTabs.find(t => t.id === tabId);
        if (event.key === 'Enter') {
            event.preventDefault();
            navigateWebTab(tabId, input.value);
        } else if (event.key === 'Escape') {
            event.preventDefault();
            if (tab) input.value = tab.url || '';
            input.blur();
        }
    }

    function openWebTabExternal(tabId) {
        const tab = state.mainTabs.find(t => t.id === tabId);
        const input = document.getElementById('mainWsWebUrlInput');
        const url = _normalizeWebUrl((input && input.value) || tab?.url || '');
        if (url && typeof _openUrlInSystemBrowser === 'function') {
            _openUrlInSystemBrowser(url);
        }
    }

    /** 网页 Tab 头部的刷新按钮：若地址栏改过则跳转到新网址，否则同 URL 重载 */
    function reloadWebTab(tabId) {
        const tab = state.mainTabs.find(t => t.id === tabId);
        if (!tab) return;
        const input = document.getElementById('mainWsWebUrlInput');
        const typed = input ? _normalizeWebUrl(input.value) : '';
        if (typed && typed !== tab.url) {
            navigateWebTab(tabId, typed);
            return;
        }
        const frame = document.getElementById('mainWsWebFrame');
        if (frame && tab.url) frame.src = tab.url;
    }

    function _renderMainWorkspace() {
        // 开 / 关 / 切换 Tab 都会走到这里：顺手把文件 Tab 存下来
        _saveMainTabs();
        const controls = createRenderActions();
        const bar = document.getElementById('mainWsTabBar');
        const tabsEl = document.getElementById('mainWsTabs');
        const host = document.getElementById('mainWsHost');
        const pageTab = document.getElementById('mainWsPageTab');
        if (!bar || !tabsEl || !host) return;

        // 主舞台标题栏常驻（无打开文件时也保留，与图1一致）
        const inShell = document.body.classList.contains('shell-project');
        bar.style.display = inShell ? 'flex' : 'none';

        if (pageTab) {
            pageTab.textContent = _PAGE_LABELS[state.currentPage] || state.currentPage;
            pageTab.classList.toggle('active', !state.mainActiveId);
        }

        controls.mount(tabsEl, state.mainTabs.map(t => {
            const active = t.id === state.mainActiveId ? ' active' : '';
            const icon = t.type === 'diff' ? '≠'
                : t.type === 'knowledge' ? '📚'
                : t.type === 'tasks' ? '🔄'
                : t.type === 'external-sessions' ? '📜'
                : t.type === 'image' ? '🖼'
                : t.type === 'web' ? '🌐' : '📄';
            const tabId = t.id;
            const dragAttr = t.type === 'knowledge' && t.docId
                ? ` draggable="true" data-kb-id="${_escAttr(t.docId)}" data-kb-title="${_escAttr(t.title)}"`
                : t.type === 'image' && t.sessionId && t.uuid
                    ? ` draggable="true" data-img-src="/api/projects/${encodeURIComponent(t.projectId || projectState.currentProjectId || '')}/external-sessions/${encodeURIComponent(t.provider || 'cursor')}/${encodeURIComponent(t.sessionId)}/images/${encodeURIComponent(t.uuid)}"`
                    : t.path
                        ? ` draggable="true" data-file-path="${_escAttr(t.path)}" data-repo-key="${_escAttr(t.repoKey || '')}" data-branch="${_escAttr(t.branch || '')}"`
                        : '';
            return `<button type="button" class="main-ws-tab${active}" role="tab"${dragAttr}
                        ${controls.click(() => adsShell.activateMainTab(tabId))} title="${_escAttr(t.path || t.title)}">
                        <span class="main-ws-tab-icon">${icon}</span>
                        <span class="main-ws-tab-label">${_escHtml(t.title)}</span>
                        <span class="main-ws-tab-close" ${controls.click(event => { event.stopPropagation(); adsShell.closeMainTab(tabId); })} title="关闭">×</span>
                    </button>`;
        }).join(''));

        const showDoc = !!state.mainActiveId;
        // 回到页面视图（host 整块隐藏）时，别把任务面板留在里面陪葬 —— 搬回侧栏，
        // 否则下次 /tasks 开侧栏会发现面板"不在家"，_openTasksPanel 把它显示在藏起来的 host 里。
        if (!showDoc || state.mainTabs.find(t => t.id === state.mainActiveId)?.type !== 'tasks') {
            _evictTasksPane();
        }
        host.style.display = showDoc ? 'flex' : 'none';
        document.querySelectorAll('.content-area > .tab-content').forEach(el => {
            if (showDoc) {
                el.classList.add('ws-hidden');
            } else {
                el.classList.remove('ws-hidden');
            }
        });
        document.getElementById('content-area')?.classList.toggle('ws-doc-active', showDoc);
        document.querySelector('.content-area')?.classList.toggle('ws-doc-active', !!showDoc);
        document.getElementById('content-area')?.classList.toggle('ws-tabbar-active', inShell);
        document.querySelector('.content-area')?.classList.toggle('ws-tabbar-active', inShell);
        if (_layout()?.classList.contains('sidebar-collapsed')) {
            _syncSidebarToggleInTitle(true);
        }
    }

    function _escHtml(s) {
        return String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }
    function _escAttr(s) {
        return _escHtml(s).replace(/'/g, '&#39;');
    }

    // 主舞台文件查看器偏好（Cursor 风格）
    const VIEW_KEYS = {
        lineNumbers: 'ads.ws.lineNumbers',
        wordWrap: 'ads.ws.wordWrap',
        treeOpen: 'ads.ws.treeOpen',
    };
    const viewPrefs = {
        lineNumbers: _lsGet(VIEW_KEYS.lineNumbers, '1') !== '0',
        wordWrap: _lsGet(VIEW_KEYS.wordWrap, '0') === '1',
        treeOpen: _lsGet(VIEW_KEYS.treeOpen, '0') === '1',
    };

    function _setViewPref(key, val) {
        viewPrefs[key] = !!val;
        _lsSet(VIEW_KEYS[key], viewPrefs[key] ? '1' : '0');
    }

    function _pathCrumbsHtml(path) {
        const parts = String(path || '').replace(/\\/g, '/').split('/').filter(Boolean);
        if (!parts.length) return _escHtml(path || '');
        return parts.map((p, i) => {
            const sub = parts.slice(0, i + 1).join('/');
            const last = i === parts.length - 1;
            if (last) return `<span class="main-ws-crumb current">${_escHtml(p)}</span>`;
            return `<span class="main-ws-crumb" title="${_escAttr(sub)}">${_escHtml(p)}</span><span class="main-ws-crumb-sep">›</span>`;
        }).join('');
    }

    function _langForPath(path) {
        const ext = (String(path || '').split('.').pop() || '').toLowerCase();
        const fname = String(path || '').split('/').pop() || '';
        const langMap = {
            py: 'python', js: 'javascript', ts: 'typescript',
            jsx: 'javascript', tsx: 'typescript',
            html: 'html', css: 'css', scss: 'scss',
            md: 'markdown', json: 'json', yml: 'yaml', yaml: 'yaml',
            toml: 'ini', ini: 'ini', env: 'ini',
            sh: 'bash', bash: 'bash', zsh: 'bash', ps1: 'powershell',
            sql: 'sql', dockerfile: 'dockerfile',
            go: 'go', rs: 'rust', java: 'java', cpp: 'cpp', cc: 'cpp',
            c: 'c', h: 'cpp', hpp: 'cpp', cs: 'csharp',
            rb: 'ruby', php: 'php', swift: 'swift', kt: 'kotlin',
            xml: 'xml', uproject: 'json', uplugin: 'json',
            vue: 'html', svelte: 'html',
        };
        if (langMap[ext]) return langMap[ext];
        if (/^dockerfile(\.|$)/i.test(fname)) return 'dockerfile';
        if (/^makefile$/i.test(fname)) return 'makefile';
        if (/\.(build|target)\.cs$/i.test(fname)) return 'csharp';
        return '';
    }

    function _highlightCode(content, path) {
        const lang = _langForPath(path);
        if (!window.hljs) return null;
        try {
            if (lang) return hljs.highlight(content, { language: lang, ignoreIllegals: true }).value;
            return hljs.highlightAuto(content).value;
        } catch {
            return null;
        }
    }

    /** 带行号 + hljs 的代码 HTML */
    function _buildCodeLinesHtml(content, path, opts = {}) {
        const showLn = opts.lineNumbers !== false && viewPrefs.lineNumbers;
        const text = (content || '').replace(/\r\n/g, '\n').replace(/\r/g, '\n');
        const lines = text.split('\n');
        const hl = _highlightCode(text, path);
        const hlLines = hl ? hl.split('\n') : null;
        return lines.map((raw, i) => {
            const lineContent = (hlLines && hlLines[i] !== undefined) ? hlLines[i] : _escHtml(raw);
            const ln = showLn ? `<span class="main-ws-ln">${i + 1}</span>` : '';
            return `<div class="main-ws-line" data-ln="${i + 1}">${ln}<span class="main-ws-line-code">${lineContent || ' '}</span></div>`;
        }).join('');
    }

    /** unified diff：双列行号 + 着色 */
    function _buildDiffLinesHtml(diffText) {
        const showLn = viewPrefs.lineNumbers;
        let oldLn = 0, newLn = 0;
        const lines = String(diffText || '').replace(/\r\n/g, '\n').split('\n');
        return lines.map(raw => {
            const esc = _escHtml(raw);
            let cls = 'ctx';
            let o = '', n = '';
            if (raw.startsWith('@@')) {
                cls = 'hunk';
                const m = raw.match(/@@\s+-(\d+)(?:,\d+)?\s+\+(\d+)/);
                if (m) { oldLn = parseInt(m[1], 10) - 1; newLn = parseInt(m[2], 10) - 1; }
            } else if (raw.startsWith('+') && !raw.startsWith('+++')) {
                cls = 'add'; newLn += 1; n = String(newLn);
            } else if (raw.startsWith('-') && !raw.startsWith('---')) {
                cls = 'del'; oldLn += 1; o = String(oldLn);
            } else if (raw.startsWith('diff ') || raw.startsWith('index ') || raw.startsWith('---') || raw.startsWith('+++')) {
                cls = 'meta';
            } else {
                oldLn += 1; newLn += 1; o = String(oldLn); n = String(newLn);
            }
            const lnHtml = showLn
                ? `<span class="main-ws-ln old">${o}</span><span class="main-ws-ln new">${n}</span>`
                : '';
            return `<div class="main-ws-line diff-${cls}">${lnHtml}<span class="main-ws-line-code">${esc || ' '}</span></div>`;
        }).join('');
    }

    function _toolbarIconsHtml(controls, tab) {
        const tabId = tab.id;
        const treeBtn = tab.type === 'knowledge' ? '' : `
            <button type="button" class="btn-icon main-ws-tool-btn${viewPrefs.treeOpen ? ' active' : ''}" title="文件树" aria-label="文件树"
                ${controls.click(() => adsShell.toggleFileTree(tabId))}>☰</button>`;
        return `
            <button type="button" class="btn-icon main-ws-tool-btn" title="菜单" aria-label="菜单"
                ${controls.click((event, node) => adsShell.toggleFileMenu(event, tabId, node))}>⋯</button>
            <button type="button" class="btn-icon main-ws-tool-btn" title="搜索 (Ctrl+F)" aria-label="搜索"
                ${controls.click(() => adsShell.toggleFileSearch(tabId))}>⌕</button>
            ${treeBtn}`;
    }

    /**
     * 后台任务 Tab：把现有的 #tasksSidePanel **搬**进主舞台，不是复制。
     *
     * 为什么必须搬：_refreshTasksPanel / _setTasksFilter / _tasksSearch / _selectTaskItem
     * 全靠 getElementById 取 #tasksPanelList / #tasksPanelOutput / .tasks-tab。
     * 克隆一份就有两套同 id 节点，刷新只会命中文档里靠前的那个（多半是藏着的），
     * 于是看着像"点了没反应"。壳层挂 #ticketDrawer / #chatPanel 也是这个搬法。
     */
    function _mountTasksPane(tab, host) {
        const panel = document.getElementById('tasksSidePanel');
        if (!panel) {
            host.innerHTML = '<div class="main-ws-error">后台任务面板未初始化</div>';
            return;
        }
        // 记住原位，关 Tab 时放回去（侧栏模式还得用）
        if (!panel.dataset.homeParent) {
            panel.dataset.homeParent = panel.parentElement?.id || 'chatPanelBody';
        }
        host.innerHTML = '';
        host.appendChild(panel);
        panel.classList.add('tasks-in-main-ws');
        panel.style.display = 'flex';
        panel.style.width = '';            // 侧栏时写死的 400px 在主舞台要撑满
        // 侧栏挤出来的占位标记跟着撤掉，否则聊天区白留 400px
        document.getElementById('chatPanelBody')?.classList.remove('has-tasks-panel');
        if (tab?.ticketId) chatState.tasksTicketFilter = tab.ticketId;
        _restoreTasksPanelWidth();
        _syncTasksHostBtn();
        _refreshTasksPanel();
    }

    /** 把面板放回侧栏原位（不销毁，保住列表选中态与内存任务表） */
    function _evictTasksPane() {
        const panel = document.getElementById('tasksSidePanel');
        if (!panel || !panel.classList.contains('tasks-in-main-ws')) return;
        const home = document.getElementById(panel.dataset.homeParent || 'chatPanelBody');
        panel.classList.remove('tasks-in-main-ws');
        panel.style.display = 'none';
        panel.style.width = '400px';
        if (home && panel.parentElement !== home) home.appendChild(panel);
    }

    async function _loadMainTabContent(id) {
        const controls = createRenderActions();
        const tab = state.mainTabs.find(t => t.id === id);
        const host = document.getElementById('mainWsHost');
        if (!tab || !host || state.mainActiveId !== id) return;

        // 切到别的 Tab 前先把面板搬走 —— 下面那句 host.innerHTML = ... 会把它连根删掉
        if (tab.type !== 'tasks') _evictTasksPane();
        if (tab.type !== 'external-sessions') _esEvictPane();

        if (tab.type === 'tasks') {
            _mountTasksPane(tab, host);
            return;
        }

        if (tab.type === 'external-sessions') {
            const pid = tab.projectId || projectState.currentProjectId || '';
            // 切项目后旧面板 DOM 还在台上（_esState.projectId 是旧项目）→ 丢掉，重新挂载
            if (externalSessionsState.esState.projectId && externalSessionsState.esState.projectId !== pid) {
                const old = host.querySelector('.external-sessions-pane');
                if (old) old.remove();
                externalSessionsState.esPaneEl = null;
                externalSessionsState.esPaneProject = '';
            }
            // 面板还在台上（重复激活同一个 Tab）→ 不动，避免重建重读
            if (host.querySelector('.external-sessions-pane')) return;
            // 有缓存且是同一个项目 → 原样放回，不重新拉数据；否则走全新挂载（首次/切项目/重开）
            if (externalSessionsState.esPaneEl && externalSessionsState.esPaneProject === pid) {
                host.innerHTML = '';
                host.appendChild(externalSessionsState.esPaneEl);
                externalSessionsState.esPaneEl = null;
                externalSessionsState.esPaneProject = '';
                // 重新放回后布局重算，恢复左右两栏滚动位置（搬 DOM 后 scrollTop 会被归零）
                requestAnimationFrame(() => {
                    const listEl = document.getElementById('esPanelList');
                    const outEl = document.getElementById('esPanelOutput');
                    if (listEl) listEl.scrollTop = externalSessionsState.esListScrollTop;
                    if (outEl) outEl.scrollTop = externalSessionsState.esOutputScrollTop;
                });
                return;
            }
            _mountExternalSessionsPane(tab, host);
            return;
        }

        if (tab.type === 'web') {
            // 网页 Tab：iframe 内嵌 + 可编辑浏览器地址栏（点击输入网址回车直接跳转）。
            if (!Array.isArray(tab.history) || !tab.history.length) {
                tab.history = [tab.url || ''];
                tab.historyIdx = 0;
            }
            const u = _escAttr(tab.url || '');
            const tabId = tab.id;
            const backDisabled = (tab.historyIdx || 0) <= 0 ? ' disabled' : '';
            const fwdDisabled = (tab.historyIdx || 0) >= tab.history.length - 1 ? ' disabled' : '';
            controls.mount(host, `
                <div class="main-ws-pane-header main-ws-web-header">
                    <div class="main-ws-web-nav">
                        <button type="button" class="btn-icon main-ws-action" id="mainWsWebBack" title="后退" ${controls.click(() => adsShell.stepWebTab(tabId, -1))}${backDisabled}>←</button>
                        <button type="button" class="btn-icon main-ws-action" id="mainWsWebFwd" title="前进" ${controls.click(() => adsShell.stepWebTab(tabId, 1))}${fwdDisabled}>→</button>
                        <button type="button" class="btn-icon main-ws-action" title="重新加载 / 跳转" ${controls.click(() => adsShell.reloadWebTab(tabId))}>↻</button>
                    </div>
                    <div class="main-ws-web-url-wrap" ${controls.click(() => document.getElementById('mainWsWebUrlInput')?.focus())}>
                        <span class="main-ws-web-url-icon">🌐</span>
                        <input id="mainWsWebUrlInput" class="main-ws-web-url-input" type="text"
                            value="${u}" placeholder="输入网址，按 Enter 跳转…"
                            spellcheck="false" autocomplete="off"
                            ${controls.bind({focusin: (_event, node) => node.select(), keydown:(event, node) => onWebUrlKeydown(event, tabId, node)})}>
                    </div>
                    <div class="main-ws-pane-actions">
                        <button type="button" class="btn-icon main-ws-action" title="在系统浏览器打开" ${controls.click(() => adsShell.openWebTabExternal(tabId))}>↗</button>
                    </div>
                </div>
                <div id="mainWsWebHint" class="main-ws-web-hint" ${builtinPreviewHref(tab.url) ? 'hidden' : ''}>部分站点（如工蜂）通过 X-Frame-Options 禁止内嵌，若下方白屏或提示"拒绝连接"，请点右上 ↗ 在系统浏览器打开</div>
                <div class="main-ws-web" style="flex:1;min-height:0;">
                    <iframe id="mainWsWebFrame" src="${u}" style="width:100%;height:100%;border:0;background:var(--ads-c-fff);"
                        referrerpolicy="no-referrer"></iframe>
                </div>`);
            // 画布游戏常拦截 mousedown；若焦点还留在工单按钮，按 Enter 会再次打开预览。
            _focusActivePreview(tabId);
            return;
        }

        if (tab.type === 'image') {
            // 外部会话图片 Tab：头部只放标题，主体是自绘图片查看器（滚轮缩放 + 左键拖动 + 双击复位）。
            const provider = tab.provider || 'cursor';
            const url = `/api/projects/${encodeURIComponent(tab.projectId || projectState.currentProjectId || '')}/external-sessions/${encodeURIComponent(provider)}/${encodeURIComponent(tab.sessionId)}/images/${encodeURIComponent(tab.uuid)}`;
            host.innerHTML = `
                <div class="main-ws-pane-header">
                    <div class="main-ws-pane-path" title="${_escAttr(tab.title || '')}">${_escHtml(tab.title || '图片')}</div>
                </div>
                <div class="main-ws-img es-image-viewer" style="flex:1;overflow:hidden;min-height:0;position:relative;">
                    <img src="${url}" alt="${_escAttr(tab.title || '')}">
                </div>`;
            _esInitImageViewer(host.querySelector('.es-image-viewer'));
            return;
        }

        if (tab.type === 'attachment' && !(tab.textPreview && /\.(md|markdown)$/i.test(tab.title))) {
            const header = uiNode('div', 'main-ws-pane-header');
            const path = uiNode('div', 'main-ws-pane-path');
            path.title = tab.path;
            path.innerHTML = _pathCrumbsHtml(tab.path);
            const actions = uiNode('div', 'main-ws-pane-actions');
            header.append(path, actions);
            const body = uiNode('div', 'main-ws-pane-body');
            host.replaceChildren(header, body);
            await _fillAttachmentPane(tab, body, actions);
            return;
        }

        const crumbs = _pathCrumbsHtml(tab.path || tab.title);
        controls.mount(host, `
            <div class="main-ws-pane-header">
                <div class="main-ws-pane-path" title="${_escAttr(tab.path || '')}">${crumbs}</div>
                <div class="main-ws-pane-actions" id="mainWsPaneActions">${_toolbarIconsHtml(controls, tab)}</div>
            </div>
            <div class="main-ws-findbar" id="mainWsFindBar" style="display:none;">
                <input type="text" id="mainWsFindInput" placeholder="在文件中查找…" autocomplete="off"
                    ${controls.bind({keydown:onFindKeydown})}>
                <span class="main-ws-find-count" id="mainWsFindCount"></span>
                <button type="button" class="btn-icon" title="上一个" ${controls.click(() => adsShell.findNext(-1))}>↑</button>
                <button type="button" class="btn-icon" title="下一个" ${controls.click(() => adsShell.findNext(1))}>↓</button>
                <button type="button" class="btn-icon" title="关闭" ${controls.click(() => adsShell.toggleFileSearch(null,false))}>✕</button>
            </div>
            <div class="main-ws-split">
                <div class="main-ws-pane-body" id="mainWsPaneBody">
                    <div class="main-ws-loading">加载中…</div>
                </div>
                <aside class="main-ws-tree" id="mainWsTree" style="display:${(viewPrefs.treeOpen && tab.type !== 'knowledge') ? 'flex' : 'none'};">
                    <div class="main-ws-tree-head">
                        <span>文件</span>
                        <button type="button" class="btn-icon main-ws-tree-refresh-btn" title="刷新文件树" ${controls.click(() => adsShell.refreshFileTree())}>↻</button>
                    </div>
                    <div class="main-ws-tree-list" id="mainWsTreeList"><div class="main-ws-loading">加载中…</div></div>
                </aside>
            </div>`);

        const body = document.getElementById('mainWsPaneBody');
        const actions = document.getElementById('mainWsPaneActions');
        try {
            if (tab.type === 'file') {
                await _fillFilePane(tab, body, actions);
            } else if (tab.type === 'attachment') {
                await _fillAttachmentPane(tab, body, actions);
            } else if (tab.type === 'diff') {
                await _fillDiffPane(tab, body, actions);
            } else if (tab.type === 'knowledge') {
                await _fillKnowledgePane(tab, body, actions);
            }
            if (body.isConnected && state.mainActiveId === tab.id && viewPrefs.treeOpen && tab.type !== 'knowledge') _loadMainWsTree(tab.path);
        } catch (e) {
            if (body) body.innerHTML = `<div class="main-ws-error">加载失败：${_escHtml(e.message || e)}</div>`;
        }
    }

    async function _fillAttachmentPane(tab, body, actions) {
        const url = '/projects/' + encodeURIComponent(tab.projectId) + '/canvas/attachments/' + encodeURIComponent(tab.title);
        const download = uiNode('a', 'btn-sm', '下载附件');
        download.href = '/api' + url + '?download=true';
        download.download = tab.title;
        actions.prepend(download);
        tab._content = '';
        const status = uiNode('p', 'main-ws-loading');
        status.setAttribute('role', 'status');
        body.replaceChildren(status);
        if (!tab.textPreview) { status.textContent = '此格式请下载后查看。'; return; }
        const active = () => body.isConnected && state.mainActiveId === tab.id && projectState.currentProjectId === tab.projectId;
        status.textContent = '正在读取附件…';
        try {
            const data = await api(url);
            if (!active()) return;
            if (!data.content) { status.textContent = '空文件'; return; }
            if (data.truncated) (body.closest('.main-ws-split') || body).before(uiNode('p', 'main-ws-loading', '仅展示前 256 KiB，下载附件可看全文。'));
            tab._content = data.content;
            if (/\.(md|markdown)$/i.test(tab.title)) {
                _mountMarkdownViewer(tab, body, actions, data.content, tab.path, _fileRawPrefix(tab));
            } else {
                body.replaceChildren(uiNode('pre', 'main-ws-attachment-text', data.content));
            }
            body.scrollTop = tab.scrollTop;
            body.addEventListener('scroll', () => { if (active()) tab.scrollTop = body.scrollTop; });
        } catch (e) {
            if (!active()) return;
            body.replaceChildren(status);
            status.textContent = '无法读取附件：' + e.message + ' ';
            const retry = uiNode('button', 'btn-sm', '重新读取');
            retry.type = 'button';
            retry.addEventListener('click', () => activateMainTab(tab.id));
            status.append(retry);
        }
    }

    async function _fillFilePane(tab, body, actions) {
        const controls = createRenderActions();
        let path = tab.path;
        let tabRef = tab;
        const imgExts = ['png', 'jpg', 'jpeg', 'gif', 'svg', 'webp', 'ico', 'bmp'];
        const modelExts = ['glb', 'gltf'];
        let ext = (path.split('.').pop() || '').toLowerCase();
        if (isVideoFile(path)) {
            mountVideoPreview(body, _fileRawUrl(tabRef, path), path.split('/').pop());
            return;
        }
        if (modelExts.includes(ext)) {
            mountModelPreview(body, _fileRawUrl(tabRef, path), tabRef.title || path.split('/').pop());
            return;
        }
        if (imgExts.includes(ext)) {
            const rawUrl = _fileRawUrl(tabRef, path);
            // 复用外部会话的图片查看器：滚轮缩放 + 左键拖动 + 双击复位
            body.innerHTML = `<div class="main-ws-img es-image-viewer" style="height:100%;overflow:hidden;position:relative;">
                <img src="${rawUrl}" alt="${_escAttr(tabRef.title)}"></div>`;
            _esInitImageViewer(body.querySelector('.es-image-viewer'));
            return;
        }

        // Diff View 开关：对当前文件拉 git diff
        if (tabRef.diffView) {
            await _fillFileAsDiff(tabRef, body, actions);
            return;
        }

        const branchParam = (!tabRef.repoKey && !tabRef.workspaceRootId && tabRef.branch) ? `&branch=${encodeURIComponent(tabRef.branch)}` : '';
        const data = await api(tabRef.workspaceRootId
            ? `/projects/${projectState.currentProjectId}/workspace-roots/${encodeURIComponent(tabRef.workspaceRootId)}/file?path=${encodeURIComponent(path)}`
            : tabRef.repoKey
            ? `/projects/${projectState.currentProjectId}/repos/${encodeURIComponent(tabRef.repoKey)}/file?path=${encodeURIComponent(path)}`
            : `/projects/${projectState.currentProjectId}/git/file?path=${encodeURIComponent(path)}${branchParam}`);
        if (data.path && data.path !== path) {
            path = String(data.path).replace(/\\/g, '/');
            const newId = tabRef.workspaceRootId
                ? ('file:ws:' + tabRef.workspaceRootId + ':' + path)
                : ((tabRef.repoKey ? 'file:' + tabRef.repoKey + ':' : 'file:') + path);
            const existing = state.mainTabs.find(t => t.id === newId && t !== tabRef);
            if (existing) {
                state.mainTabs = state.mainTabs.filter(t => t !== tabRef);
                tabRef = existing;
            } else {
                tabRef.id = newId;
            }
            tabRef.path = path;
            tabRef.title = path.split('/').pop() || path;
            state.mainActiveId = tabRef.id;
            _renderMainWorkspace();
            const pathEl = document.querySelector('.main-ws-pane-path');
            if (pathEl) {
                pathEl.innerHTML = _pathCrumbsHtml(path);
                pathEl.title = path;
            }
            if (actions) controls.mount(actions, _toolbarIconsHtml(controls, tabRef));
        }
        const content = (data.content || '').replace(/\r\n/g, '\n');
        tabRef._content = content;
        ext = (path.split('.').pop() || '').toLowerCase();

        if (ext === 'md' || ext === 'markdown') {
            _mountMarkdownViewer(tabRef, body, actions, content, path, _fileRawPrefix(tabRef));
            return;
        }

        if (actions) controls.mount(actions, _toolbarIconsHtml(controls, tabRef));
        _renderCodePane(body, content, path);
        _applyFileLineAnchor(tabRef, body);
    }

    function _kbScopeLabel(scope) {
        if (scope === 'system') return '系统';
        if (scope === 'project') return '项目';
        return '全局';
    }

    async function _fillKnowledgePane(tab, body, actions) {
        const controls = createRenderActions();
        const data = await api(`/knowledge/index/${tab.docId}`);
        const content = String(data.content || '').replace(/\r\n/g, '\n');
        tab._content = content;
        const display = data.display_name || data.filename || tab.title || ('#' + tab.docId);
        const scopeLabel = _kbScopeLabel(data.scope);
        tab.title = display;
        tab.filename = data.filename || tab.filename || '';
        tab.path = `知识库/${scopeLabel}/${display}`;
        _renderMainWorkspace();
        const pathEl = document.querySelector('.main-ws-pane-path');
        if (pathEl) {
            pathEl.innerHTML = _pathCrumbsHtml(tab.path);
            pathEl.title = tab.filename || tab.path;
        }
        if (actions) {
            const browseNav = (typeof kbBrowseNavHtml === 'function') ? kbBrowseNavHtml(controls, tab.docId) : '';
            controls.mount(actions, `
                ${browseNav}
                <span class="main-ws-badge">${_escHtml(scopeLabel)}</span>
                ${_toolbarIconsHtml(controls, tab)}`);
        }
        _mountMarkdownViewer(tab, body, actions, content, display);
    }

    async function _fillFileAsDiff(tab, body, actions) {
        const controls = createRenderActions();
        if (actions) controls.mount(actions, _toolbarIconsHtml(controls, tab));
        try {
            const url = `/projects/${projectState.currentProjectId}/git/file-diff?path=${encodeURIComponent(tab.path)}`;
            const data = await api(url);
            const diff = data.diff || '';
            tab._content = diff || data.content || '';
            if (diff) {
                _renderDiffPane(body, diff);
            } else if (data.content) {
                body.innerHTML = `<div class="main-ws-diff-empty">相对基线无改动，显示文件内容</div>`;
                _renderCodePane(body, data.content, tab.path, { append: true });
            } else {
                body.innerHTML = `<div class="main-ws-error">无 diff / 文件内容为空</div>`;
            }
        } catch (e) {
            body.innerHTML = `<div class="main-ws-error">Diff 加载失败：${_escHtml(e.message || e)}</div>`;
        }
    }

    function _renderCodePane(body, content, path, opts = {}) {
        const wrap = viewPrefs.wordWrap ? ' wrap' : '';
        const html = _buildCodeLinesHtml(content.slice(0, 200000), path);
        const block = `<div class="main-ws-code-block${wrap}" data-raw="${_escAttr(content.slice(0, 200000))}">
            <pre class="main-ws-code hljs"><code>${html}</code></pre>
        </div>`;
        if (opts.append) body.insertAdjacentHTML('beforeend', block);
        else body.innerHTML = block;
    }

    /** tab.lineStart/lineEnd 锚点 → 代码行高亮 + 滚动到范围起始行（居中）。
     *  来源：代码引用卡 / 报错链接 openRepoFileFromChat(path, start, end) → openMain。 */
    function _applyFileLineAnchor(tab, body) {
        const s = parseInt(tab && tab.lineStart, 10) || 0;
        if (!s || !body) return;
        const e = parseInt(tab.lineEnd, 10) || s;
        const from = Math.max(1, s);
        let first = null;
        body.querySelectorAll('.main-ws-line').forEach(el => {
            const ln = parseInt(el.dataset.ln, 10) || 0;
            if (ln >= from && ln <= e) {
                el.classList.add('main-ws-line-hl');
                if (!first) first = el;
            }
        });
        if (first) first.scrollIntoView({ block: 'center' });
    }

    function _renderDiffPane(body, diff) {
        const wrap = viewPrefs.wordWrap ? ' wrap' : '';
        const html = _buildDiffLinesHtml(diff.slice(0, 200000));
        body.innerHTML = `<div class="main-ws-code-block main-ws-diff-block${wrap}" data-raw="${_escAttr(diff.slice(0, 200000))}">
            <pre class="main-ws-code hljs main-ws-diff"><code>${html}</code></pre>
        </div>`;
    }

    function _fileRawPrefix(tab) {
        if (tab && tab.workspaceRootId) {
            return `/api/projects/${projectState.currentProjectId}/workspace-roots/${encodeURIComponent(tab.workspaceRootId)}/file-raw?path=`;
        }
        if (tab && tab.repoKey) {
            return `/api/projects/${projectState.currentProjectId}/repos/${encodeURIComponent(tab.repoKey)}/file-raw?path=`;
        }
        return `/api/projects/${projectState.currentProjectId}/git/file-raw?path=`;
    }

    function _fileRawUrl(tab, path) {
        return _fileRawPrefix(tab) + encodeURIComponent(path || '');
    }

    function _mountMarkdownViewer(tab, body, actions, content, path, rawPrefix) {
        const toggle = uiNode('button', 'btn-icon main-ws-action');
        toggle.type = 'button';
        toggle.id = 'mainWsMdToggle';
        toggle.title = '切换源码/预览';
        const render = () => {
            toggle.textContent = tab.mdSource ? '预览' : '源码';
            _renderMdOrSource(body, content, path, !tab.mdSource, rawPrefix);
        };
        toggle.addEventListener('click', () => { tab.mdSource = !tab.mdSource; render(); });
        actions?.prepend(toggle);
        render();
    }

    function _renderMdOrSource(body, content, path, preview, rawPrefix) {
        if (preview && window.marked) {
            body.innerHTML = `<div class="main-ws-md">${_renderMdDocument(content)}</div>`;
            _highlightMdCode(body);
            body.querySelectorAll('img').forEach(img => {
                const src = img.getAttribute('src') || '';
                if (src && !src.startsWith('http') && !src.startsWith('/') && !src.startsWith('data:')) {
                    const dir = path.includes('/') ? path.slice(0, path.lastIndexOf('/') + 1) : '';
                    const prefix = rawPrefix || `/api/projects/${projectState.currentProjectId}/git/file-raw?path=`;
                    img.src = prefix + encodeURIComponent(dir + src);
                }
            });
        } else {
            _renderCodePane(body, content, path);
        }
    }

    async function _fillDiffPane(tab, body, actions) {
        const controls = createRenderActions();
        let branch = null;
        if (tab.ticketId) {
            try {
                const t = await api(`/projects/${projectState.currentProjectId}/tickets/${tab.ticketId}`);
                branch = t.branch_name || null;
            } catch {}
        }
        const url = `/projects/${projectState.currentProjectId}/git/file-diff?path=${encodeURIComponent(tab.path)}${branch ? `&branch=${encodeURIComponent(branch)}` : ''}`;
        const data = await api(url);
        const diff = data.diff || '';
        const content = data.content || '';
        tab._content = diff || content;

        if (actions) {
            controls.mount(actions, `
                <span class="main-ws-badge">${diff ? 'vs main' : '文件'}</span>
                <button type="button" class="btn-icon main-ws-action" ${controls.click(() => adsShell.openMain({type:'file',path:tab.path}))} title="打开文件">📄</button>
                ${_toolbarIconsHtml(controls, tab)}`);
        }

        if (diff) {
            _renderDiffPane(body, diff);
        } else if (content) {
            _renderCodePane(body, content, tab.path);
        } else {
            body.innerHTML = `<div class="main-ws-error">无 diff / 文件内容为空</div>`;
        }
    }

    function getMainTabContent(id) {
        const tab = state.mainTabs.find(t => t.id === id);
        return tab?._content || '';
    }

    function toggleFileMenu(ev, tabId, button = ev?.currentTarget) {
        ev?.stopPropagation?.();
        document.getElementById('mainWsFileMenu')?.remove();
        const tab = state.mainTabs.find(t => t.id === tabId) || state.mainTabs.find(t => t.id === state.mainActiveId);
        if (!tab) return;
        const btn = button || document.querySelector('.main-ws-tool-btn');
        const rect = btn?.getBoundingClientRect?.() || { bottom: 80, right: 40 };
        const isFile = tab.type === 'file';
        const isKb = tab.type === 'knowledge';
        const diffOn = !!tab.diffView || tab.type === 'diff';
        const menu = document.createElement('div');
        menu.id = 'mainWsFileMenu';
        menu.className = 'main-ws-file-menu';
        menu.style.cssText = `top:${rect.bottom + 4}px;right:${Math.max(8, window.innerWidth - rect.right)}px;`;
        menu.innerHTML = isKb ? `
            <button type="button" class="main-ws-menu-item" data-act="copy">Copy Document Name</button>
            <button type="button" class="main-ws-menu-item" data-act="copy-content">Copy File Content</button>
            <button type="button" class="main-ws-menu-item" data-act="cite-chat">引用到 AI 聊天</button>
            <div class="main-ws-menu-sep"></div>
            <button type="button" class="main-ws-menu-item toggle" data-act="linenum">
                <span>Line Numbers</span>
                <span class="main-ws-switch${viewPrefs.lineNumbers ? ' on' : ''}"></span>
            </button>
            <button type="button" class="main-ws-menu-item toggle" data-act="wrap">
                <span>Word Wrap</span>
                <span class="main-ws-switch${viewPrefs.wordWrap ? ' on' : ''}"></span>
            </button>` : `
            <button type="button" class="main-ws-menu-item" data-act="copy">Copy Relative Path</button>
            <button type="button" class="main-ws-menu-item" data-act="copy-full">Copy Absolute Path</button>
            <button type="button" class="main-ws-menu-item" data-act="copy-content">Copy File Content</button>
            <button type="button" class="main-ws-menu-item" data-act="cite-chat">引用到 AI 聊天</button>
            <div class="main-ws-menu-sep"></div>
            <button type="button" class="main-ws-menu-item" data-act="reveal">Reveal in File Explorer</button>
            <button type="button" class="main-ws-menu-item" data-act="repo">Open in Repo Tab</button>
            <div class="main-ws-menu-sep"></div>
            <button type="button" class="main-ws-menu-item toggle" data-act="diff" ${isFile ? '' : 'disabled'}>
                <span>Diff View</span>
                <span class="main-ws-switch${diffOn ? ' on' : ''}"></span>
            </button>
            <button type="button" class="main-ws-menu-item toggle" data-act="linenum">
                <span>Line Numbers</span>
                <span class="main-ws-switch${viewPrefs.lineNumbers ? ' on' : ''}"></span>
            </button>
            <button type="button" class="main-ws-menu-item toggle" data-act="wrap">
                <span>Word Wrap</span>
                <span class="main-ws-switch${viewPrefs.wordWrap ? ' on' : ''}"></span>
            </button>`;
        document.body.appendChild(menu);
        menu.addEventListener('click', async (e) => {
            const item = e.target.closest('[data-act]');
            if (!item || item.disabled) return;
            const act = item.dataset.act;
            const path = tab.path || '';
            if (act === 'copy') {
                await navigator.clipboard.writeText(isKb ? (tab.filename || tab.title || path) : path);
                showToast(isKb ? '已复制文档名' : '已复制相对路径', 'success');
            } else if (act === 'copy-full') {
                const full = _absPathForOpenTab(tab, path);
                await navigator.clipboard.writeText(full);
                showToast('已复制绝对路径', 'success');
            } else if (act === 'copy-content') {
                await navigator.clipboard.writeText(tab._content || '');
                showToast('已复制文件内容', 'success');
            } else if (act === 'reveal') {
                const full = _absPathForOpenTab(tab, path).replace(/\//g, '\\');
                await navigator.clipboard.writeText(full);
                showToast('路径已复制（可在资源管理器打开）', 'info');
            } else if (act === 'repo') {
                if (typeof switchTab === 'function') switchTab('repo');
                setTimeout(() => { if (typeof viewRepoFile === 'function') viewRepoFile(path, null); }, 300);
            } else if (act === 'cite-chat') {
                menu.remove();
                if (typeof citeDocumentToChat === 'function') {
                    await citeDocumentToChat(tab);
                }
                return;
            } else if (act === 'diff' && isFile) {
                tab.diffView = !tab.diffView;
                menu.remove();
                _loadMainTabContent(tab.id);
                return;
            } else if (act === 'linenum') {
                _setViewPref('lineNumbers', !viewPrefs.lineNumbers);
                menu.remove();
                _loadMainTabContent(tab.id);
                return;
            } else if (act === 'wrap') {
                _setViewPref('wordWrap', !viewPrefs.wordWrap);
                menu.remove();
                _loadMainTabContent(tab.id);
                return;
            }
            menu.remove();
        });
        setTimeout(() => {
            const closer = (e) => {
                if (!menu.contains(e.target)) { menu.remove(); document.removeEventListener('mousedown', closer); }
            };
            document.addEventListener('mousedown', closer);
        }, 0);
    }

    let _findIdx = -1;
    let _findHits = [];

    function toggleFileSearch(tabId, force) {
        const bar = document.getElementById('mainWsFindBar');
        if (!bar) return;
        const show = force === undefined ? bar.style.display === 'none' : !!force;
        bar.style.display = show ? 'flex' : 'none';
        if (show) {
            const input = document.getElementById('mainWsFindInput');
            input?.focus();
            input?.select();
        } else {
            _clearFindHits();
        }
    }

    function onFindKeydown(e) {
        if (e.key === 'Escape') { toggleFileSearch(null, false); return; }
        if (e.key === 'Enter') {
            e.preventDefault();
            _runFind(e.shiftKey ? -1 : 1);
        } else {
            clearTimeout(onFindKeydown._t);
            onFindKeydown._t = setTimeout(() => _runFind(0), 120);
        }
    }

    function _clearFindHits() {
        document.querySelectorAll('.main-ws-line.find-hit, .main-ws-line.find-active')
            .forEach(el => el.classList.remove('find-hit', 'find-active'));
        _findHits = [];
        _findIdx = -1;
        const c = document.getElementById('mainWsFindCount');
        if (c) c.textContent = '';
    }

    function _runFind(dir) {
        const input = document.getElementById('mainWsFindInput');
        const q = (input?.value || '').trim();
        _clearFindHits();
        if (!q) return;
        const lines = [...document.querySelectorAll('#mainWsPaneBody .main-ws-line')];
        const low = q.toLowerCase();
        _findHits = lines.filter(el => (el.textContent || '').toLowerCase().includes(low));
        _findHits.forEach(el => el.classList.add('find-hit'));
        const c = document.getElementById('mainWsFindCount');
        if (!_findHits.length) {
            if (c) c.textContent = '无结果';
            return;
        }
        if (dir === 0) _findIdx = 0;
        else if (dir > 0) _findIdx = (_findIdx + 1) % _findHits.length;
        else _findIdx = (_findIdx - 1 + _findHits.length) % _findHits.length;
        _findHits[_findIdx].classList.add('find-active');
        _findHits[_findIdx].scrollIntoView({ block: 'center' });
        if (c) c.textContent = `${_findIdx + 1}/${_findHits.length}`;
    }

    function findNext(dir) { _runFind(dir || 1); }

    function toggleFileTree(tabId) {
        const tab = state.mainTabs.find(t => t.id === (tabId || state.mainActiveId));
        if (tab?.type === 'knowledge') return; // 知识库文档无仓库文件树
        _setViewPref('treeOpen', !viewPrefs.treeOpen);
        const tree = document.getElementById('mainWsTree');
        const btn = document.querySelector('.main-ws-tool-btn[aria-label="文件树"]');
        if (tree) tree.style.display = viewPrefs.treeOpen ? 'flex' : 'none';
        if (btn) btn.classList.toggle('active', viewPrefs.treeOpen);
        if (viewPrefs.treeOpen) {
            _loadMainWsTree(tab?.path);
        }
    }

    let _wsTreeSeq = 0;

    /** 侧栏树跟当前文件走同一个仓库。主仓库的 Tab 没有 repoKey，就用识别结果里的主仓库。 */
    async function _wsTreeRepoKey(tab, forceRefresh = false) {
        let repos = (repoState.repoLoadedFor === projectState.currentProjectId && repoState.repoList && Array.isArray(repoState.repoList.repos))
            ? repoState.repoList.repos
            : [];
        if ((forceRefresh || !repos.length) && projectState.currentProjectId) {
            try {
                const q = forceRefresh ? '?refresh=1' : '';
                const data = await api(`/projects/${projectState.currentProjectId}/repos${q}`);
                repoState.repoList = data;
                repoState.repoLoadedFor = projectState.currentProjectId;
                repos = data.repos || [];
            } catch {
                return (tab && tab.repoKey) ? tab.repoKey : '';
            }
        }
        if (tab && tab.repoKey && repos.some(r => r.key === tab.repoKey)) {
            return tab.repoKey;
        }
        const primary = repos.find(r => r.source === 'primary') || repos[0];
        return primary ? primary.key : ((tab && tab.repoKey) || '');
    }

    async function _fetchWsLevel(repoKey, relPath, workspaceRootId) {
        const q = relPath ? `?path=${encodeURIComponent(relPath)}` : '';
        if (workspaceRootId) {
            return await api(`/projects/${projectState.currentProjectId}/workspace-roots/${encodeURIComponent(workspaceRootId)}/tree${q}`);
        }
        if (repoKey) {
            return await api(`/projects/${projectState.currentProjectId}/repos/${encodeURIComponent(repoKey)}/tree${q}`);
        }
        const tree = await api(`/projects/${projectState.currentProjectId}/git/tree`);
        return { entries: tree.children || [] };
    }

    function _wsPathEq(a, b) {
        return String(a || '').replace(/\\/g, '/') === String(b || '').replace(/\\/g, '/');
    }

    function _renderWsLevel(nodes, depth) {
        const dirs = (nodes || []).filter(n => n.type === 'directory');
        const files = (nodes || []).filter(n => n.type !== 'directory' && n.type !== 'truncated');
        return [...dirs, ...files].map(n => {
            const path = (n.path || n.name || '').replace(/\\/g, '/');
            const name = n.name || path.split('/').pop();
            if (n.type === 'directory') {
                return `<div class="main-ws-tree-item dir" style="--d:${depth}" data-dir-path="${_escAttr(path)}" data-depth="${depth}" data-loaded="0">
                    <span class="main-ws-tree-arrow">▸</span>${_escHtml(name)}</div>
                    <div class="main-ws-tree-children" style="display:none"></div>`;
            }
            return `<div class="main-ws-tree-item file" draggable="true" style="--d:${depth}" data-path="${_escAttr(path)}" title="${_escAttr(path)}">${_escHtml(name)}</div>`;
        }).join('');
    }

    function _wsFindItem(list, kind, value) {
        const attr = kind === 'dir' ? 'data-dir-path' : 'data-path';
        const sel = kind === 'dir' ? '.main-ws-tree-item.dir' : '.main-ws-tree-item.file';
        const nodes = [...list.querySelectorAll(sel)];
        return nodes.find(el => _wsPathEq(el.getAttribute(attr), value))
            || nodes.find(el => String(el.getAttribute(attr) || '').toLowerCase() === String(value || '').toLowerCase());
    }

    async function _expandWsDir(el, repoKey) {
        const children = el && el.nextElementSibling;
        if (!children || !children.classList.contains('main-ws-tree-children')) return;
        if (el.dataset.loaded !== '1') {
            const depth = parseInt(el.dataset.depth || '0', 10);
            const listEl = document.getElementById('mainWsTreeList');
            const wsId = (listEl && listEl.dataset.workspaceRootId) || '';
            const data = await _fetchWsLevel(wsId ? '' : repoKey, el.getAttribute('data-dir-path') || '', wsId);
            children.innerHTML = _renderWsLevel(data.entries || [], depth + 1);
            el.dataset.loaded = '1';
        }
        children.style.display = '';
        const arrow = el.querySelector('.main-ws-tree-arrow');
        if (arrow) arrow.textContent = '▾';
        el.classList.add('open');
    }

    function toggleWsDir(el) {
        const list = document.getElementById('mainWsTreeList');
        const children = el && el.nextElementSibling;
        if (!list || !children) return;
        if (children.style.display !== 'none' && el.dataset.loaded === '1') {
            children.style.display = 'none';
            const arrow = el.querySelector('.main-ws-tree-arrow');
            if (arrow) arrow.textContent = '▸';
            el.classList.remove('open');
            return;
        }
        _expandWsDir(el, list.dataset.repoKey || '').catch(() => {});
    }

    /** 沿文件路径把祖先目录展开，再把文件滚到树的中间。 */
    async function _revealWsPath(list, filePath, repoKey, seq) {
        const parts = String(filePath || '').replace(/\\/g, '/').split('/').filter(Boolean);
        if (!parts.length) return;
        let acc = '';
        for (const seg of parts.slice(0, -1)) {
            if (seq !== _wsTreeSeq) return;
            acc = acc ? acc + '/' + seg : seg;
            const dirEl = _wsFindItem(list, 'dir', acc);
            if (!dirEl) return;
            try {
                await _expandWsDir(dirEl, repoKey);
            } catch {
                return;
            }
        }
        if (seq !== _wsTreeSeq) return;
        const fileEl = _wsFindItem(list, 'file', parts.join('/'));
        if (!fileEl) return;
        list.querySelectorAll('.main-ws-tree-item.file.active').forEach(el => el.classList.remove('active'));
        fileEl.classList.add('active');
        const listRect = list.getBoundingClientRect();
        const elRect = fileEl.getBoundingClientRect();
        list.scrollTop += (elRect.top + elRect.height / 2) - (listRect.top + listRect.height / 2);
    }

    async function _loadMainWsTree(activePath, forceRefresh = false) {
        const controls = createRenderActions();
        const list = document.getElementById('mainWsTreeList');
        if (!list || !projectState.currentProjectId) return;
        const seq = ++_wsTreeSeq;
        const tab = state.mainTabs.find(t => t.id === state.mainActiveId);
        const path = String(activePath || tab?.path || '').replace(/\\/g, '/');
        list.innerHTML = `<div class="main-ws-loading">加载中…</div>`;
        try {
            const wsId = (tab && tab.workspaceRootId) || '';
            list.dataset.workspaceRootId = wsId;
            const repoKey = wsId ? '' : await _wsTreeRepoKey(tab, forceRefresh);
            if (seq !== _wsTreeSeq) return;
            list.dataset.repoKey = repoKey || '';
            let data;
            try {
                data = await _fetchWsLevel(repoKey, '', wsId);
            } catch (firstErr) {
                // 若缓存的 repoKey 失效（例如刚切换项目），强制刷新一次仓库列表再重试。
                // 引擎目录没有 repoKey，失败就直接报，不要改去拉 git 树。
                if (!wsId && !forceRefresh) {
                    const retryKey = await _wsTreeRepoKey(tab, true);
                    if (seq !== _wsTreeSeq) return;
                    list.dataset.repoKey = retryKey || '';
                    data = await _fetchWsLevel(retryKey, '');
                } else {
                    throw firstErr;
                }
            }
            if (seq !== _wsTreeSeq) return;
            const entries = data.entries || [];
            if (!entries.length) {
                controls.mount(list, `<div class="main-ws-tree-err-box">
                    <div style="color:var(--text-muted);font-size:12px;">仓库为空</div>
                    <button type="button" class="main-ws-tree-retry-btn" ${controls.click(() => adsShell.refreshFileTree())}>↻ 刷新</button>
                </div>`);
                return;
            }
            list.innerHTML = _renderWsLevel(entries, 0);
            list.onclick = (e) => {
                const file = e.target.closest('.main-ws-tree-item.file');
                if (file && list.contains(file)) {
                    openMain({
                        type: 'file',
                        path: file.getAttribute('data-path') || '',
                        repoKey: list.dataset.workspaceRootId ? '' : (list.dataset.repoKey || ''),
                        workspaceRootId: list.dataset.workspaceRootId || '',
                    });
                    return;
                }
                const dir = e.target.closest('.main-ws-tree-item.dir');
                if (dir && list.contains(dir)) toggleWsDir(dir);
            };
            if (path) await _revealWsPath(list, path, list.dataset.repoKey || '', seq);
        } catch (e) {
            if (seq !== _wsTreeSeq) return;
            controls.mount(list, `<div class="main-ws-tree-err-box">
                <div class="main-ws-error" style="padding:0;">树加载失败</div>
                <button type="button" class="main-ws-tree-retry-btn" ${controls.click(() => adsShell.refreshFileTree())}>↻ 刷新重试</button>
            </div>`);
        }
    }

    function refreshFileTree() {
        const tab = state.mainTabs.find(t => t.id === state.mainActiveId);
        _loadMainWsTree(tab?.path, true);
    }

    // Ctrl+F in file pane
    function findInActiveTab(e) {
        if (!(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== 'f') return;
        if (!state.mainActiveId) return;
        const host = document.getElementById('mainWsHost');
        if (!host || host.style.display === 'none') return;
        e.preventDefault();
        toggleFileSearch(state.mainActiveId, true);
    }

    return {
        init,
        enterProject,
        leaveProject,
        getState: () => ({
            ...state,
            sidebarCollapsed: !!_layout()?.classList.contains('sidebar-collapsed'),
            mainTabs: state.mainTabs.map(t => ({ id: t.id, type: t.type, title: t.title, path: t.path })),
        }),
        setSidebarCollapsed,
        toggleSidebar,
        openRight,
        closeRight,
        toggleRight,
        setRightTab,
        toggleRightSplit,
        setRightMode,
        isProjectShell,
        notifyPage,
        focusPage,
        openMain,
        activateMainTab,
        closeMainTab,
        closeAllMainTabs,
        reloadWebTab,
        navigateWebTab,
        stepWebTab,
        onWebUrlKeydown,
        openWebTabExternal,
        getMainTabContent,
        evictTasksPane: _evictTasksPane,
        hasTasksTab: () => state.mainTabs.some(t => t.type === 'tasks'),
        isTasksTabActive: () => state.mainActiveId === 'tasks:panel',
        toggleFileMenu,
        toggleFileSearch,
        toggleFileTree,
        refreshFileTree,
        toggleWsDir,
        onFindKeydown,
        findNext,
        remountChatToWorkbench,
        remountTicketToWorkbench,
        syncSidebarToggleInTitle: () => {
            if (_layout()?.classList.contains('sidebar-collapsed')) {
                _syncSidebarToggleInTitle(true);
            }
        },
    };
})();

/** 切换项目侧栏（Cursor 风格）— 委托 shell */
function toggleProjectSidebar() {
    if (typeof adsShell !== 'undefined' && adsShell.toggleSidebar) {
        adsShell.toggleSidebar();
        return;
    }
    // 兜底：无 shell 时直接改 class
    const layout = document.querySelector('#projectPage .project-layout');
    if (!layout) {
        showToast('请先进入项目', 'info');
        return;
    }
    layout.classList.toggle('sidebar-collapsed');
}
function initProjectSidebarState() {
    /* 已并入 adsShell.init */
}

/**
 * 初始化项目名称输入监听
 */
function initProjectNameListener() {
    const projectNameInput = document.getElementById('projectName');
    const localPathInput = document.getElementById('projectLocalPath');

    projectNameInput.addEventListener('input', () => {
        const name = projectNameInput.value.trim();
        if (name) {
            // 自动生成本地路径
            localPathInput.value = generateLocalPath(name);
        } else {
            // 清空时恢复默认提示
            localPathInput.value = '';
        }
    });
}

/**
 * 选择本地路径（显示常用路径建议）
 * 由于浏览器安全限制，Web 应用无法调用系统文件夹对话框
 * 这里显示常用路径供用户选择和编辑
 */
async function selectLocalPath() {
    try {
        const response = await api('/filesystem/available-paths');
        if (response.paths && response.paths.length > 0) {
            // 显示路径选择对话框
            showPathSelector(response.paths);
        } else {
            showToast('无法获取可用路径列表', 'warning');
        }
    } catch (e) {
        console.error('获取路径列表失败:', e);
        showToast('请手动输入路径（如：D:/Projects/my-game）', 'info');
    }
}

/**
 * 显示路径选择对话框
 */
function showPathSelector(paths) {
    const controls = createRenderActions();
    // 创建模态框
    const modal = document.createElement('div');
    modal.className = 'modal-overlay';
    modal.id = 'pathSelectorModal';

    document.getElementById('pathSelectorModal')?.remove();
    const pathOptions = paths.map(item =>
        `<div class="path-option" ${controls.click(() => selectPath(item.path))}>
            <span class="path-icon">${item.exists ? '📁' : '📝'}</span>
            <span class="path-text">${escapeHtml(item.path)}</span>
            ${!item.exists ? '<span class="path-hint">（建议）</span>' : ''}
        </div>`
    ).join('');

    controls.mount(modal, `
        <div class="modal">
            <div class="modal-header">
                <h3>选择本地仓库路径</h3>
                <button class="btn-icon" ${controls.click(() => closePathSelector())}>&times;</button>
            </div>
            <div class="modal-body">
                <div class="path-list">
                    ${pathOptions}
                </div>
                <p class="path-tip">💡 提示：选择路径后，请在输入框中手动添加项目文件夹名称（如：/my-game）</p>
            </div>
            <div class="modal-footer">
                <button class="btn" ${controls.click(() => closePathSelector())}>取消</button>
            </div>
        </div>
    `);

    document.body.appendChild(modal);
    openModal('pathSelectorModal');
}

/**
 * 选择的路径
 */
function selectPath(path) {
    const localPathInput = document.getElementById('projectLocalPath');
    
    // 如果路径末尾没有斜杠，添加斜杠
    if (!path.endsWith('/')) {
        path += '/';
    }
    
    // 获取项目名称
    const projectName = document.getElementById('projectName').value.trim();
    if (projectName) {
        // 自动添加项目名称（英文）
        const englishName = chineseToPinyin(projectName);
        localPathInput.value = path + englishName;
    } else {
        // 只选择路径，不添加项目名
        localPathInput.value = path;
    }
    
    closePathSelector();
}

/**
 * 关闭路径选择器
 */
function closePathSelector() {
    closeModal('pathSelectorModal');
    const modal = document.getElementById('pathSelectorModal');
    if (modal) {
        modal.remove();
    }
}

export {
    adsShell,
    initProjectNameListener,
    selectLocalPath,
    toggleProjectSidebar,
};
