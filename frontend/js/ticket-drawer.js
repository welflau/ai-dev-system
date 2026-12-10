import {
    DISPLAY_STATUS_LABELS, closeModal, formatDate, getArtifactIcon, getStatusLabel, openArtifactHistory,
    showToast, toDisplayStatus, toggleArtifactGroup, tryFormatJson,
} from './agents.js';
import { api } from './api.js';
import { canvasReturnBreadcrumb, isCanvasTicketVisit } from './project-canvas.js';
import { getStatusColor } from './commands.js';
import { createRenderActions } from './dom/list-controls.js';
import { escHtml, escapeHtml } from './dom/text.js';
import { _extSearchQuery } from './extension-search.js';
import { _renderPacksView, switchBundleTab } from './extensions.js';
import { switchAgentConfigTab, switchTab } from './navigation.js';
import { refreshBoard } from './projects.js';
import { adsShell } from './shell.js';
import { chatState, projectState, ticketState } from './state.js';
import {
    _applyDockedDrawerReserve, _applyDrawerDockPreference, _bindTicketDrawerScrollPersist,
    _clearDockedDrawerReserve, _loadDependencyDetails, _loadDependents, _saveTicketDrawerScroll,
    _startTicketActionProgress, _ticketDrawerScrollEl, _ticketDrawerScrollPos,
    _ticketDrawerScrollSnapshot, _ticketDrawerScrollTicketId, closeDrawer, openTicketLiveChat,
    openTicketLiveTask, toggleCollapsible,
} from './ticket-artifacts.js';
import {
    _loadUnifiedTimeline, _renderTicketBlockedCard, _renderTicketPendingGate,
    _scrollToTicketPendingGate, _syncDrawerStatusPill, renderDiagnosisPanel,
    renderSourceSection, renderTicketActions, scrollDrawerSection, submitTicketComment,
    toggleSecondaryLogs,
} from './timeline.js';
import { loadTicketSpec as _loadTicketOpenSpec, openSpecEvidence, specStampLabel } from './ticket-spec.js';
import { formatDateTime, openArtifactFile } from './workspace-files.js';

// ==================== 工单详情抽屉 ====================

/** AI 生图开关：单个紧凑按钮（跟 OpenSpec 印章同排显示），点击即切换 */
function _buildAigcStamp(controls, data) {
    if (!data) return '';
    const on = Number(data.use_aigc || 0) === 1;
    const tid = data.id || '';
    return `<button class="aigc-mini-btn ${on ? 'on' : 'off'}"
        title="资产落地未命中资产库时，用 LightAI 生图并回填覆盖占位图（生图有成本）；点击切换"
        ${controls.click(() => toggleTicketAigc(tid, on))}>🖼 AI 生图 ${on ? '开' : '关'}</button>`;
}

/** 切换工单 AI 生图开关（PUT 更新 use_aigc，重开抽屉刷新状态） */
async function toggleTicketAigc(ticketId, currentlyOn) {
    if (!projectState.currentProjectId || !ticketId) return;
    const next = !currentlyOn;
    try {
        await api(`/projects/${projectState.currentProjectId}/tickets/${ticketId}`, {
            method: 'PUT', body: { use_aigc: next },
        });
        showToast(next ? '已开启 AI 生图：后续资产落地会投递生图' : '已关闭 AI 生图', 'success');
        openTicketDrawer(ticketId);
        refreshBoard();
    } catch (e) {
        showToast(`切换失败: ${e.message}`, 'error');
    }
}

/** 构建三层能力提示横幅：告知用户当前缺哪层、走哪条路径 */
/** 工单卡片上的 OpenSpec 印章小标签 */
function _buildOpenSpecStampMini(stage, action) {
    const MAP = {
        proposed: { text: '📐', title: 'OpenSpec Proposed',  color: '#a855f7' },
        applied:  { text: '📐', title: 'OpenSpec Applied',   color: '#a855f7' },
        verified: { text: '📐✓',title: 'OpenSpec Verified',  color: '#34d058' },
        archived: { text: '📐', title: 'OpenSpec Archived',  color: '#8b949e' },
    };
    const s = MAP[stage];
    if (!s) return '';
    return `<span class="openspec-stamp-mini" style="color:${s.color};border-color:${s.color}60;" title="${s.title}">${s.text} ${escHtml(specStampLabel(stage, action))}</span>`;
}

function _buildCapabilityBanner(controls, hasSP, hasOS) {
    const missing = [];
    if (!hasOS) missing.push({ label: 'OpenSpec', icon: '📐', inner: 'openspec', desc: '规范层' });
    if (!hasSP) missing.push({ label: 'Superpowers', icon: '⚡', inner: 'packs', desc: '纪律层' });
    if (missing.length === 0) return '';  // 全装了，不显示

    const path = missing.length === 2 ? '标准 ADS 流水线'
        : !hasOS ? 'ADS + 纪律约束（Superpowers）'
        : 'ADS + 规范层（OpenSpec）';

    const chips = missing.map(m =>
        `<button type="button" class="cap-missing-chip"
              ${controls.click(event => { event.stopPropagation(); openCapabilityInstallPage(m.inner); })}
              title="点击前往安装">
            ${m.icon} 未安装 ${m.label}
            <span class="cap-chip-arrow">→</span>
        </button>`
    ).join('');

    return `<div class="cap-banner">
        <span class="cap-banner-icon">ℹ</span>
        <span class="cap-banner-text">${chips}</span>
        <span class="cap-banner-path">当前路径：${escHtml(path)}</span>
    </div>`;
}

/** 工单「未安装」芯片 → Agent/扩展 里对应的安装页 */
let _pendingPackHighlight = '';

function openCapabilityInstallPage(inner) {
    const tab = inner === 'openspec' ? 'openspec' : 'packs';
    if (typeof closeDrawer === 'function') closeDrawer();
    // OpenSpec 还在「Agent / 扩展」的 inner-tab 里，ConfigPack 搬到了「套件与插件」页
    if (tab === 'openspec') {
        switchTab('settings-agents');
        switchAgentConfigTab('openspec');
    } else {
        _pendingPackHighlight = 'superpowers';
        switchTab('bundles');
        switchBundleTab('packs');
    }
    const scrollToInstall = () => {
        const target = tab === 'openspec'
            ? (document.getElementById('openspecActionsCard') || document.getElementById('inner-panel-openspec'))
            : (document.getElementById('availablePacksList') || document.getElementById('bundle-panel-packs'));
        target?.scrollIntoView({ behavior: 'smooth', block: 'start' });
        if (tab === 'packs') _applyPendingPackHighlight();
    };
    requestAnimationFrame(() => setTimeout(scrollToInstall, 80));
}

function _applyPendingPackHighlight() {
    const name = _pendingPackHighlight;
    if (!name) return;
    // 有搜索关键词时目标可能被过滤掉了 —— 深链跳转优先于搜索，先清掉再定位
    if ((_extSearchQuery['packs'] || '').trim()) {
        const input = document.getElementById('packSearchInput');
        if (input) input.value = '';
        _extSearchQuery['packs'] = '';
        _renderPacksView();
    }
    const el = document.querySelector(`#availablePacksList [data-pack-name="${CSS.escape(name)}"]`);
    if (!el) return;
    _pendingPackHighlight = '';
    el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    el.style.boxShadow = '0 0 0 2px rgba(239,68,68,0.55)';
    setTimeout(() => { el.style.boxShadow = ''; }, 2200);
}

/**
 * 构建三层状态总览栏
 * hasSP: Superpowers Pack 已安装
 * hasOS: OpenSpec 已初始化
 * ticketData: 工单详情（status / openspec_stage 等）
 */
/**
 * 三层状态栏单个节点。done/active 且给了 jump 时可点击跳时间轴。
 * @param {string} label   节点文字
 * @param {string} cls      tlb-done | tlb-pending
 * @param {boolean} active  是否当前阶段
 * @param {string} jumpActions  逗号分隔 action（空=不可点）
 * @param {string} jumpStatuses 逗号分隔 to_status
 * @param {string} extraStyle   额外内联样式（如 blocked 染色）
 */
function _tlbNode(controls, label, cls, active, jumpActions, jumpStatuses, extraStyle) {
    const clickable = !!(jumpActions || jumpStatuses);
    const clickCls = clickable ? ' tlb-clickable' : '';
    const onclick = clickable
        ? ` ${controls.click(() => _jumpToTimelineByStage(jumpActions || '',jumpStatuses || ''))} title="跳到时间轴对应记录"`
        : '';
    const styleAttr = extraStyle ? ` style="${extraStyle}"` : '';
    return `<span class="tlb-node ${cls}${active ? ' tlb-active' : ''}${clickCls}"${styleAttr}${onclick}>${label}</span>`;
}

function _buildThreeLayerBar(controls, hasSP, hasOS, ticketData) {
    // 只要有任何一层有内容才显示
    if (!hasSP && !hasOS && !ticketData.openspec_stage) return '';

    const ticketStatus = ticketData.status || '';

    // ── 规范层（OpenSpec）──────────────────────────────────────────
    let specHtml = '';
    if (hasOS || ticketData.openspec_stage) {
        const nodes = ['Propose','Apply','Verify','Archive'].map(label => {
            const phase = label.toLowerCase();
            return `<button type="button" class="tlb-node tlb-pending tlb-clickable" data-spec-phase="${phase}"
                title="查看阶段产物" ${controls.click(() => openSpecEvidence(ticketData.id,phase))}>${label}</button>`;
        }).join('<span class="tlb-arrow">──</span>');
        specHtml = `<div class="tlb-row tlb-spec">
            <span class="tlb-layer-icon" title="规范层">📐</span>
            <div class="tlb-nodes">${nodes}</div><small class="spec-row-hint"></small>
        </div>`;
    }

    // ── 纪律层（Superpowers）──────────────────────────────────────
    let discHtml = '';
    if (hasSP) {
        // Superpowers 只有两态：装了 Pack（待激活）或已激活（dev 阶段有记录）
        // 用展示态：曾进入开发/审查/完成/阻塞 即视为已激活
        const disp = (typeof toDisplayStatus === 'function') ? toDisplayStatus(ticketStatus) : ticketStatus;
        const activated = ['in_progress', 'in_review', 'done', 'blocked'].includes(disp)
            || /development|testing|review|deploy|engine_compile|self_test|play_test|acceptance/.test(ticketStatus || '');
        const dCls = activated ? 'tlb-done' : 'tlb-pending';
        const dJump = activated ? 'superpowers_skill' : '';
        discHtml = `<div class="tlb-row tlb-discipline">
            <span class="tlb-layer-icon" title="纪律层">⚡</span>
            <div class="tlb-nodes">
                ${_tlbNode(controls, 'TDD', dCls, false, dJump, '', '')}
                <span class="tlb-arrow">·</span>
                ${_tlbNode(controls, '调试规范', dCls, false, dJump, '', '')}
                <span class="tlb-arrow">·</span>
                ${_tlbNode(controls, '验证铁律', dCls, false, dJump, '', '')}
            </div>
        </div>`;
    }

    // ── 编排层（Harness/ADS）─────────────────────────────────────
    // keys 必须覆盖细粒度 status；看板「已完成」= testing_done/deployed，以前只写了 done → 全灰
    const HARNESS_PHASES = [
        { keys: ['pending', 'todo', 'planning_done', 'planning_in_progress'], label: '需求',
          jumpActions: 'write_prd,decompose', jumpStatuses: 'pending,planning_done' },
        { keys: ['architecture', 'architecture_done', 'architecture_in_progress'], label: '架构',
          jumpActions: 'design_architecture', jumpStatuses: 'architecture_done,architecture_in_progress' },
        { keys: ['development', 'development_in_progress', 'development_done',
                 'engine_compile_pending', 'engine_compile_failed', 'engine_compile_passed',
                 'self_test_failed', 'development_failed', 'blocked', 'cancelled'], label: '开发',
          jumpActions: 'develop,rework,fix_issues',
          jumpStatuses: 'development_done,development_in_progress,engine_compile_failed,self_test_failed,development_failed' },
        { keys: ['testing', 'testing_in_progress', 'testing_failed', 'play_test_failed',
                 'play_test_passed'], label: '测试',
          jumpActions: 'run_tests',
          jumpStatuses: 'testing_done,testing_failed,testing_in_progress,play_test_failed' },
        { keys: ['in_review', 'acceptance_passed', 'acceptance_rejected', 'review_passed'], label: '审查',
          jumpActions: 'code_review,acceptance_review',
          jumpStatuses: 'in_review,acceptance_passed,acceptance_rejected,review_passed' },
        { keys: ['done', 'testing_done', 'deployed', 'deploying', 'completed'], label: '完成',
          jumpActions: '', jumpStatuses: 'done,testing_done,deployed' },
    ];
    let hIdx = HARNESS_PHASES.findIndex(p => p.keys.includes(ticketStatus));
    // 兜底：映射到展示态后再找（避免新 status 未进 keys 时整条灰掉）
    if (hIdx < 0 && typeof toDisplayStatus === 'function') {
        const disp = toDisplayStatus(ticketStatus);
        const DISP_TO_H = { pending: 0, todo: 0, in_progress: 2, in_review: 4, done: 5, blocked: 2, cancelled: 2 };
        if (disp in DISP_TO_H) hIdx = DISP_TO_H[disp];
    }
    const isBlocked = ticketStatus === 'blocked';
    const isCancelled = ticketStatus === 'cancelled';
    const isTerminalDone = ['testing_done', 'deployed', 'done', 'completed'].includes(ticketStatus);
    const hNodes = HARNESS_PHASES.map((p, i) => {
        let done = false, active = false;
        if (isTerminalDone) {
            // 看板「已完成」：整条编排层点亮，落在「完成」
            done = true;
            active = (i === HARNESS_PHASES.length - 1);
        } else if (hIdx >= 0) {
            done = i < hIdx;
            active = i === hIdx;
        }
        const extraStyle = (active && isBlocked)
            ? 'border-color:rgba(239,68,68,.5);color:var(--ads-c-ef4444);'
            : (active && isCancelled)
                ? 'border-color:rgba(139,148,158,.4);color:var(--ads-c-8b949e);'
                : '';
        const cls = done ? 'tlb-done' : 'tlb-pending';
        const label = (active && isBlocked) ? `${escHtml(p.label)} ⚠` : escHtml(p.label);
        const lit = done || active;
        return _tlbNode(controls, label, cls, active,
            lit ? p.jumpActions : '', lit ? p.jumpStatuses : '', extraStyle);
    }).join('<span class="tlb-arrow">→</span>');
    const harnessHtml = `<div class="tlb-row tlb-harness">
        <span class="tlb-layer-icon" title="编排层">🔧</span>
        <div class="tlb-nodes">${hNodes}</div>
    </div>`;

    const legendHtml = `<div class="tlb-legend">
        <span class="tlb-legend-item"><span class="tlb-dot tlb-dot-done"></span>已完成</span>
        <span class="tlb-legend-item"><span class="tlb-dot tlb-dot-active"></span>进行中</span>
        <span class="tlb-legend-item"><span class="tlb-dot tlb-dot-pending"></span>待进行</span>
    </div>`;
    return `<div class="three-layer-bar">${specHtml}${discHtml}${harnessHtml}${legendHtml}</div>`;
}

/**
 * 从三层状态栏的节点跳到时间轴上对应的日志条目。
 * @param {string} actionsCsv  逗号分隔的候选 action（匹配 data-action）
 * @param {string} statusCsv   逗号分隔的候选 to_status（匹配 data-to-status）
 *
 * 命中策略：优先 action 匹配，其次 to_status 匹配；多条命中取最新（DOM 中最靠下）。
 * 命中项若在折叠的「详细日志」区，先展开再滚动 + 高亮闪烁。
 */
function _jumpToTimelineByStage(actionsCsv, statusCsv) {
    const container = document.getElementById('unifiedTimeline');
    if (!container) return;
    const actions  = (actionsCsv || '').split(',').map(s => s.trim()).filter(Boolean);
    const statuses = (statusCsv  || '').split(',').map(s => s.trim()).filter(Boolean);

    const items = [...container.querySelectorAll('.log-item')];
    const matchIn = (predFn) => items.filter(predFn);

    // 优先按 action，其次按 to_status
    let hits = actions.length
        ? matchIn(el => actions.includes(el.dataset.action || ''))
        : [];
    if (!hits.length && statuses.length) {
        hits = matchIn(el => statuses.includes(el.dataset.toStatus || ''));
    }
    if (!hits.length) {
        // 诊断：把 DOM 里实际存在的 action/status 打出来，方便定位映射缺口
        const seenActions = [...new Set(items.map(el => el.dataset.action).filter(Boolean))];
        const seenStatus  = [...new Set(items.map(el => el.dataset.toStatus).filter(Boolean))];
        console.warn('[stage-jump] no hit',
            { wantActions: actions, wantStatuses: statuses,
              logItemCount: items.length, seenActions, seenStatus });
        if (typeof showToast === 'function') showToast('该阶段暂无时间轴记录', 'info');
        return;
    }

    const secondary = document.getElementById('secondaryLogsContent');
    const primaryHits = hits.filter(el => !secondary || !secondary.contains(el));
    const pool = primaryHits.length ? primaryHits : hits;
    const target = pool[pool.length - 1];
    if (secondary && secondary.contains(target) && secondary.style.display === 'none') {
        document.getElementById('timelineSection')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
        return;
    }

    const section = document.getElementById('timelineSection');
    if (section) section.scrollIntoView({ behavior: 'smooth', block: 'nearest' });

    setTimeout(() => {
        target.scrollIntoView({ behavior: 'smooth', block: 'center' });
        target.classList.add('timeline-jump-highlight');
        setTimeout(() => target.classList.remove('timeline-jump-highlight'), 1600);
    }, 0);
}

let drawerOpenSequence = 0;
async function openTicketDrawer(ticketId, {canvasOrigin = null} = {}) {
    const openSequence = ++drawerOpenSequence;
    const controls = createRenderActions();
    if (!projectState.currentProjectId) return;

    // 壳层下不再使用 Dock 占位；非壳层保留旧 Dock 偏好
    if (!(typeof adsShell !== 'undefined' && adsShell.isProjectShell())) {
        _applyDrawerDockPreference();
    }

    // 联动聊天面板 — 设置当前工单上下文
    chatState.chatCurrentTicketId = ticketId;
    const openForProject = projectState.currentProjectId;
    const isCurrent = () => openForProject === projectState.currentProjectId && openSequence === drawerOpenSequence
        && (!canvasOrigin || isCanvasTicketVisit(canvasOrigin));

    try {
        const data = await api(`/projects/${projectState.currentProjectId}/tickets/${ticketId}${canvasOrigin ? '?readonly=true' : ''}`);
        // 请求在路上时用户已切项目：禁止把旧项目工单画进新项目右栏
        if (!isCurrent()) return;
        const drawerTitle = document.getElementById('drawerTitle');
        const drawerBody = document.getElementById('drawerBody');
        _bindTicketDrawerScrollPersist();
        _saveTicketDrawerScroll();
        ticketState.ticketDrawerScrollRestoring = true;

        drawerTitle.textContent = data.title;
        window._currentDrawerTicketStatus = data.status || '';
        window._currentDrawerTicket = data;
        ticketState.showSecondaryLogs = false;
        _syncDrawerStatusPill(null, data.status);

        // 能力提示横幅：检测 OpenSpec / Superpowers 安装状态（项目级，非工单级）
        const _installedPacks = (() => {
            try { return JSON.parse(projectState.currentProject?.installed_packs || '[]'); } catch { return []; }
        })();
        const _hasSP = _installedPacks.includes('superpowers');
        // OpenSpec：调项目级 /openspec/status 端点，检测 openspec/ 目录是否存在
        let _hasOS = false;
        try {
            const _osStatus = await api(`/projects/${projectState.currentProjectId}/openspec/status`);
            _hasOS = !!(_osStatus.initialized);
        } catch { _hasOS = null; }
        if (!isCurrent()) return;
        const _capBanner = _hasOS === null ? '<div class="spec-note">暂时无法读取项目的 OpenSpec 配置</div>' : _buildCapabilityBanner(controls, _hasSP, _hasOS);
        const _aigcStamp = _buildAigcStamp(controls, data);
        const _layerBar  = _buildThreeLayerBar(controls, _hasSP, _hasOS, data);

        if (data.pending_gate) {
            const gid = String(data.pending_gate.ticket_id || '');
            if (gid && gid !== data.id) data.pending_gate = null;
            const gpaths = [...(data.pending_gate?.preview_paths || []), ...(data.pending_gate?.preview_urls || []).map(item => item.path)];
            if (data.status === 'director_clip_trial_ready' && data.pending_gate
                && !gpaths.some((p) => /\.(mp4|webm)$/i.test(String(p || '')))) {
                data.pending_gate = null;
            }
        }
        if (!data.pending_gate && /_ready$/.test(data.status || '')) {
            const files = data.output_files || [];
            const clipReady = data.status === 'director_clip_trial_ready';
            const hasClip = files.some((p) => /\.(mp4|webm)$/i.test(String(p || '')));
            if (!clipReady || hasClip) {
                data.pending_gate = {
                    type: 'confirm_video_gate',
                    previewOnly: true,
                    title: '确认当前制作产物',
                    preview_paths: files,
                    ticket_id: data.id,
                    project_id: data.project_id || projectState.currentProjectId || '',
                    _state: 'pending',
                };
            }
        }
        window._currentDrawerPendingGate = data.pending_gate || null;

        // 基本信息
        let html = `
        <div class="drawer-sticky-nav" id="drawerStickyNav">
            <div class="drawer-nav-row">
                <button type="button" class="drawer-nav-btn" ${controls.click(() => scrollDrawerSection('top'))}>↑ 顶部</button>
                <button type="button" class="drawer-nav-btn" ${controls.click(() => scrollDrawerSection('drawerSectionInfo'))}>基本信息</button>
                <button type="button" class="drawer-nav-btn canvas-locate-btn" ${controls.click(() => {
                    if (projectState.currentProjectId !== openForProject) return;
                    closeDrawer({persistRight: false});
                    switchTab('canvas', canvasOrigin || {pid: openForProject, tid: data.id});
                })}>定位到画布</button>
                ${data.status === 'blocked' ? `<button type="button" class="drawer-nav-btn" ${controls.click(() => scrollDrawerSection('drawerSectionBlocked'))}>阻塞原因</button>` : ''}
                ${data.pending_gate ? `<button type="button" class="drawer-nav-btn" ${controls.click(() => scrollDrawerSection('drawerSectionPendingGate'))}>待确认</button>` : ''}
                <button type="button" class="drawer-nav-btn" ${controls.click(() => scrollDrawerSection('drawerSectionArtifacts'))}>产出</button>
                <button type="button" class="drawer-nav-btn" ${controls.click(() => scrollDrawerSection('timelineSection'))}>时间轴</button>
                <button type="button" class="drawer-nav-btn drawer-nav-btn-task" ${controls.click(() => openTicketLiveTask())}>📟 后台任务</button>
            </div>
            <div id="ticketActionProgress" class="ticket-action-progress" data-ticket-id="${escHtml(data.id)}"${['blocked','deployed','cancelled','completed','done'].includes(data.status) ? ' style="display:none;"' : ''}>
                <div class="progress-head">
                    <span class="progress-icon">⚡</span>
                    <span class="progress-title">正在干什么</span>
                    <span class="progress-health-badge">⚪ —</span>
                    <span class="progress-no-percent" style="display:none;" title="UE 构建工具链不输出百分比。只显示活性 + 最新一行。">无精确 %ⓘ</span>
                </div>
                <div class="progress-action-line">
                    <code class="progress-action-name">加载中…</code>
                    <span class="progress-elapsed"></span>
                    <span class="progress-silence"></span>
                </div>
                <div class="progress-action-hint" style="display:none;"></div>
                <div class="progress-latest-log">正在读取当前执行状态…</div>
                <div class="progress-foot">
                    ${data.pending_gate ? `<a class="action-link" ${controls.click(() => _scrollToTicketPendingGate())}>✅ 去确认</a>` : ''}
                    <a class="action-link" ${controls.click(() => openTicketLiveTask())}>📟 打开后台任务</a>
                    <a class="action-link" ${controls.click(() => openTicketLiveChat())}>↗ 对话</a>
                </div>
            </div>
            ${data.status === 'blocked' ? `<div class="ticket-sticky-gate-slot">${_renderTicketBlockedCard(controls, data)}</div>` : ''}
            ${data.pending_gate ? `<div class="ticket-sticky-gate-slot">${_renderTicketPendingGate(controls, data.pending_gate)}</div>` : ''}
        </div>
        ${_capBanner}
        ${_layerBar}
        <div class="drawer-section" id="drawerSectionInfo">
            <h4>基本信息</h4>
            <div class="detail-grid">
                <span class="detail-label">状态</span>
                <span class="detail-value"><span class="tag tag-module" title="${escHtml(data.status_label || data.status)}">${escHtml(DISPLAY_STATUS_LABELS[toDisplayStatus(data.status)] || data.status_label || data.status)}</span></span>
                <span class="detail-label">模块</span>
                <span class="detail-value">${escHtml(data.module || '-')}</span>
                <span class="detail-label">类型</span>
                <span class="detail-value">${escHtml(data.type || '-')}</span>
                <span class="detail-label">优先级</span>
                <span class="detail-value">P${data.priority}</span>
                <span class="detail-label">负责 Agent</span>
                <span class="detail-value">${escHtml(data.assigned_agent || '待分配')}</span>
                <span class="detail-label">预估工时</span>
                <span class="detail-value">${data.estimated_hours ? data.estimated_hours + ' 小时' : '-'}</span>
                <span class="detail-label">创建时间</span>
                <span class="detail-value">${formatDateTime(data.created_at)}</span>
                ${data.started_at ? `<span class="detail-label">开始时间</span><span class="detail-value">${formatDateTime(data.started_at)}</span>` : ''}
                ${data.completed_at ? `<span class="detail-label">完成时间</span><span class="detail-value">${formatDateTime(data.completed_at)}</span>` : ''}
                ${data.source_ticket_id ? `<span class="detail-label">衍生自</span><span class="detail-value"><a class="action-link" ${controls.click(() => openTicketDrawer(data.source_ticket_id))} title="查看原工单" style="cursor:pointer;">#${escHtml(data.source_ticket_id.slice(-6))} →</a></span>` : ''}
                ${data.change_count > 0 ? `<span class="detail-label">变更次数</span><span class="detail-value"><span style="color:var(--warning);font-size:11px;">🔄 ${data.change_count} 次</span></span>` : ''}
                <span class="detail-label">标记</span>
                <span class="detail-value" style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                    ${data.openspec_stage ? _buildOpenSpecStampMini(data.openspec_stage, data.openspec_action) : ''}
                    ${_aigcStamp}
                </span>
            </div>
        </div>`;

        // 描述（支持 Markdown 图片语法渲染）
        if (data.description) {
            let descHtml;
            if (window.marked) {
                try {
                    // 只渲染图片和基础格式，其余文字仍转义
                    descHtml = marked.parse(data.description);
                } catch (e) {
                    descHtml = `<p>${escHtml(data.description)}</p>`;
                }
            } else {
                descHtml = `<p>${escHtml(data.description)}</p>`;
            }
            html += `
            <div class="drawer-section">
                <h4>描述</h4>
                <div class="ticket-description" style="font-size:13px; color:var(--text-secondary); line-height:1.7;">${descHtml}</div>
            </div>`;
        }

        // 操作按钮
        html += renderTicketActions(controls, data);

        // 🔗 创建来源（会话溯源区块）
        html += renderSourceSection(controls, data);

        // 🩺 诊断面板（blocked 工单显著位置）
        html += renderDiagnosisPanel(controls, data);

        // 依赖关系
        let depsArr = [];
        try {
            depsArr = data.dependencies ? JSON.parse(data.dependencies) : [];
        } catch (e) { depsArr = []; }

        if (depsArr.length > 0) {
            html += `
            <div class="drawer-section">
                <h4>🔗 前置依赖 (${depsArr.length})</h4>
                <div class="subtask-list" id="drawerDepsList"></div>
            </div>`;
            // 异步加载依赖工单详情
            setTimeout(() => _loadDependencyDetails(depsArr), 100);
        }

        // 查找依赖此工单的后续工单（反向依赖）
        html += `<div id="drawerDependentsSection"></div>`;
        if (data.id) {
            setTimeout(() => _loadDependents(data.id, data.project_id), 150);
        }

        // 子工单（child_tickets — 真正的工单，有完整状态机）
        const childTickets = data.child_tickets || [];
        if (childTickets.length > 0) {
            html += `
            <div class="drawer-section">
                <h4>子工单 (${childTickets.length})</h4>
                <div class="subtask-list">
                    ${childTickets.map(ct => {
                        const ctShortId = (ct.id || '').slice(-6);
                        const ctStatusColor = getStatusColor(ct.status);
                        const ctStatusLabel = ct.status_label || getStatusLabel(ct.status);
                        return `
                        <div class="subtask-item child-ticket-link ${ct.status === 'deployed' ? 'completed' : ''}"
                             ${controls.click(event => { event.stopPropagation(); openTicketDrawer(ct.id); })}
                             title="点击查看子工单详情">
                            <span class="subtask-icon" style="font-size:11px;">🎫</span>
                            <span class="tl-id-badge" style="font-size:11px; margin-right:4px;">#${ctShortId}</span>
                            <span class="subtask-title" style="flex:1;">${escHtml(ct.title)}</span>
                            <span class="tl-status-badge" style="font-size:11px; border-left:2px solid ${ctStatusColor}; padding:1px 6px;">${escHtml(ctStatusLabel)}</span>
                        </div>`;
                    }).join('')}
                </div>
            </div>`;
        }

        // 「子任务」区块已隐藏：subtasks 表是拆单时 AI 生成的文字清单，
        // 全库恒为 pending、无 Agent 消费、无勾选交互、不影响流转（纯展示且误导）。
        // 真正驱动执行的是子工单 childTickets（下方「子工单」区块）。数据保留在后端，需要时再启用。
        // const subtasks = data.subtasks || []; if (subtasks.length > 0) { ... 原渲染逻辑见 git 历史 ... }

        // 产物
        // Smart Probe 评分（策划阶段产出）
        const smartProbeScore = (() => {
            const prdArt = (data.artifacts || []).find(a => a.type === 'prd');
            if (!prdArt) return null;
            try { const d = JSON.parse(prdArt.content || '{}'); return d.smart_probe_score ?? null; } catch { return null; }
        })();
        if (smartProbeScore !== null) {
            const color = smartProbeScore >= 20 ? 'var(--success)' : smartProbeScore >= 15 ? 'var(--warning)' : 'var(--danger)';
            const label = smartProbeScore >= 20 ? '需求清晰 ✅' : smartProbeScore >= 15 ? '已补假设 🟡' : '信息不足 🔴';
            html += `<div class="drawer-section" style="padding:8px 12px; background:${color}15; border-left:3px solid ${color}; border-radius:4px; margin-bottom:8px;">
                <span style="font-size:12px; color:${color}; font-weight:600;">📊 Smart Probe ${label}</span>
                <span style="font-size:11px; color:var(--text-muted); margin-left:8px;">清晰度 ${smartProbeScore}/25</span>
            </div>`;
        }

        // 代码审查三级结果（快速预览）
        const reviewArt = (data.artifacts || []).find(a => a.type === 'code_review' || a.name?.includes('审查'));
        if (reviewArt) {
            try {
                const rd = JSON.parse(reviewArt.content || '{}');
                const critical = rd.critical_issues || [];
                const warnings = rd.warnings || [];
                if (critical.length > 0 || warnings.length > 0) {
                    html += `<div class="drawer-section" style="padding:8px 12px; background:var(--bg); border:1px solid var(--border); border-radius:4px; margin-bottom:8px;">
                        <div style="font-size:12px; font-weight:600; margin-bottom:6px;">🔍 代码审查摘要</div>
                        ${critical.map(i => `<div style="font-size:11px; color:var(--danger); margin:2px 0;">🔴 ${escHtml(i)}</div>`).join('')}
                        ${warnings.slice(0,2).map(w => `<div style="font-size:11px; color:var(--warning); margin:2px 0;">🟡 ${escHtml(w)}</div>`).join('')}
                    </div>`;
                }
            } catch {}
        }

        const artifacts = data.artifacts || [];
        const ticketBranch = data.branch_name || '';
        if (artifacts.length > 0) {
            // 按 name 分组，每组内按 created_at 升序，最新的排最后
            const groups = new Map();
            for (const a of artifacts) {
                const key = a.name || a.type || a.id;
                if (!groups.has(key)) groups.set(key, []);
                groups.get(key).push(a);
            }

            const renderOneArtifact = (controls, a, isHistory = false) => {
                let fileList = [];
                try {
                    const meta = a.metadata ? (typeof a.metadata === 'string' ? JSON.parse(a.metadata) : a.metadata) : {};
                    if (meta.git && meta.git.files) fileList = meta.git.files;
                } catch {}
                if (fileList.length === 0) {
                    try {
                        const parsed = JSON.parse(a.content || '{}');
                        if (parsed.files) {
                            fileList = Array.isArray(parsed.files) ? parsed.files : Object.keys(parsed.files);
                        } else if (parsed.dev_result && parsed.dev_result.files) {
                            fileList = Object.keys(parsed.dev_result.files);
                        }
                    } catch {}
                }
                if (fileList.length === 0 && a.path) fileList = [a.path];
                const commitHash = (() => { try { const m = a.metadata ? (typeof a.metadata === 'string' ? JSON.parse(a.metadata) : a.metadata) : {}; return m.git?.commit_hash || ''; } catch { return ''; } })();

                let filesHtml = '';
                if (fileList.length > 0) {
                    filesHtml = '<div class="artifact-file-list">';
                    fileList.forEach(f => {
                        const filePath = typeof f === 'string' ? f : (f.path || f.name || '');
                        const fileName = filePath.split('/').pop();
                        const dirPath = filePath.includes('/') ? filePath.substring(0, filePath.lastIndexOf('/') + 1) : '';
                        filesHtml += `<a class="artifact-file-link" ${controls.click(event => { event.stopPropagation(); openArtifactFile(filePath, ticketBranch); })} title="${escapeHtml(filePath)}${ticketBranch ? ' (' + escapeHtml(ticketBranch) + ')' : ''}">
                            <span class="file-icon">📄</span>
                            <span class="file-dir">${escHtml(dirPath)}</span><span class="file-name">${escHtml(fileName)}</span>
                        </a>`;
                    });
                    filesHtml += '</div>';
                }

                const isScreenshot = a.type === 'screenshot';
                const imgHtml = isScreenshot && a.path
                    ? `<div class="artifact-screenshot"><img src="${escapeHtml(a.path)}" alt="${escapeHtml(a.name)}" style="max-width:100%;border-radius:4px;margin-top:8px;cursor:pointer;" ${controls.click((event, node) => { event.stopPropagation(); window.open(node.src,'_blank'); })}></div>`
                    : '';

                const pathBadge = (!isScreenshot && a.path)
                    ? `<div style="margin-top:6px;" ${controls.click(event => { event.stopPropagation(); })}>
                           <span class="artifact-path-badge" title="${escapeHtml(a.path)}" ${controls.click(event => { event.stopPropagation(); openArtifactFile(a.path, ticketBranch); })}>
                               <span class="path-icon">📁</span>${escHtml(a.path)}
                           </span>
                       </div>`
                    : '';

                const rawContent = tryFormatJson(a.content);
                const contentBlockId = 'acb-' + a.id;
                const contentBlock = (!isScreenshot && rawContent)
                    ? `<div class="collapsible-block" ${controls.click(event => { event.stopPropagation(); })} id="${escapeHtml(contentBlockId)}">
                           <div class="collapsible-preview" ${controls.click(() => toggleCollapsible(contentBlockId))}>${escHtml(rawContent)}</div>
                           <div class="collapsible-toggle" ${controls.click(() => toggleCollapsible(contentBlockId))}>
                               <span>展开查看</span><span class="toggle-arrow">▼</span>
                           </div>
                       </div>`
                    : '';

                const historyStyle = isHistory ? 'margin-top:6px;opacity:0.7;border-left:2px solid var(--border-color);padding-left:8px;' : '';
                return `
                <div class="artifact-card" style="${historyStyle}">
                    <div style="display:flex; align-items:center; gap:8px; font-size:13px;">
                        <span>${getArtifactIcon(a.type)}</span>
                        <span style="font-weight:500;">${escHtml(a.name || a.type)}</span>
                        <span class="tag tag-module" style="font-size:11px;">${escHtml(a.type)}</span>
                        ${commitHash ? `<span style="font-size:10px;color:var(--text-muted);font-family:monospace;">${escHtml(commitHash)}</span>` : ''}
                        ${isHistory ? `<span style="font-size:11px;color:var(--text-muted);">历史</span>` : ''}
                        ${!String(a.id).startsWith('SYN-OUT-') ? `<button type="button" class="btn btn-sm" ${controls.click(event => {
                            event.stopPropagation();
                            if (projectState.currentProjectId !== openForProject) return;
                            if (isHistory) closeModal('artifactHistoryModal');
                            closeDrawer({persistRight:false});
                            switchTab('canvas',{pid:openForProject,tid:data.id,scope:data.id,view:'assets',key:'art:'+a.id});
                        })}>定位到画布</button>` : ''}
                        <span style="font-size:11px; color:var(--text-muted); margin-left:auto;">${formatDate(a.created_at)}</span>
                    </div>
                    ${pathBadge}
                    ${filesHtml}
                    ${imgHtml}
                    ${contentBlock}
                </div>`;
            };

            const groupsHtml = [...groups.values()].map(group => {
                const latest = group[group.length - 1];
                const older = group.slice(0, -1);
                const bodyId = 'agrpbody-' + latest.id;
                const showHistory = () => openArtifactHistory(latest.name || latest.type, historyControls =>
                    [...older].reverse().map(a => renderOneArtifact(historyControls, a, true)).join(''));

                const historyBtn = older.length > 0
                    ? `<button class="btn btn-sm artifact-history-btn" ${controls.click(event => {
                        event.stopPropagation(); showHistory();
                    })}>🕘 历史 (${older.length})</button>`
                    : '';

                // 分类头（默认全部折叠，点击展开该分类最新版本详情）
                return `
                <div class="artifact-group">
                    <div class="artifact-group-head" ${controls.click((_event, node) => toggleArtifactGroup(bodyId, node))}>
                        <span class="artifact-group-arrow">▸</span>
                        <span>${getArtifactIcon(latest.type)}</span>
                        <span style="font-weight:500;">${escHtml(latest.name || latest.type)}</span>
                        <span class="tag tag-module" style="font-size:11px;">${escHtml(latest.type)}</span>
                        ${historyBtn}
                        <span style="font-size:11px;color:var(--text-muted);margin-left:auto;">${formatDate(latest.created_at)}</span>
                    </div>
                    <div class="artifact-group-body" id="${escapeHtml(bodyId)}" style="display:none;">
                        ${renderOneArtifact(controls, latest)}
                    </div>
                </div>`;
            }).join('');

            const uniqueCount = groups.size;
            const totalCount = artifacts.length;
            const histTotal = totalCount - uniqueCount;
            const dupNote = histTotal > 0 ? ` <span style="font-size:11px;color:var(--text-muted);font-weight:normal;">(${uniqueCount} 类 · ${histTotal} 个历史版本，点击分类展开)</span>` : '';

            html += `
            <div class="drawer-section" id="drawerSectionArtifacts">
                <h4>产出文件 (${uniqueCount})${dupNote}${ticketBranch ? ` <span class="req-branch-tag" style="font-size:11px;font-weight:normal;">🌿 ${escHtml(ticketBranch)}</span>` : ''}</h4>
                ${groupsHtml}
            </div>`;
        }

        // OpenSpec 内容面板（有 specs 时展示，异步加载）
        html += `
        <div class="drawer-section" id="openspecPanel" tabindex="-1" data-ticket="${escapeHtml(data.id)}" data-enabled="${_hasOS === true}" data-stage="${escapeHtml(data.openspec_stage || '')}" style="display:none;">
            <div style="display:flex;align-items:center;gap:8px;margin-bottom:10px;">
                <h4 style="margin:0;">📐 OpenSpec 规范</h4>
                <span id="openspecStageBadge"></span>
            </div>
            <div class="spec-evidence"></div>
            <div class="openspec-tabs" id="openspecTabs"></div>
            <div class="openspec-content" id="openspecContent">
                <div style="color:var(--text-muted);font-size:12px;padding:8px;">加载中…</div>
            </div>
        </div>`;

        // 统一时间轴（logs + comments 合并，异步加载）
        html += `
        <div class="drawer-section" id="timelineSection">
            <div class="timeline-header">
                <h4>📋 进展时间轴</h4>
                <button class="btn-text-sm" ${controls.click(() => toggleSecondaryLogs())} id="secondaryLogsToggle" title="Grep / Read / ToolSearch 等工具流水，默认折叠">工具流水</button>
            </div>
            <div class="log-timeline" id="unifiedTimeline" style="padding-left:24px;">
                <div style="color:var(--text-muted);font-size:13px;">加载中…</div>
            </div>
            <div class="comment-input-bar">
                <textarea id="commentInput" placeholder="输入指令或评论，Agent 执行时将优先遵循…" rows="2"></textarea>
                <button class="comment-send-btn" ${controls.click(() => submitTicketComment(data.id))}>发送</button>
            </div>
        </div>`;

        controls.mount(drawerBody, html);
        if (canvasOrigin?.camera) {
            drawerBody.querySelector('#drawerStickyNav').prepend(canvasReturnBreadcrumb(canvasOrigin, data.title, () => closeDrawer({persistRight:false})));
        }
        _bindTicketDrawerScrollPersist();

        // OpenSpec 内容异步加载
        _loadTicketOpenSpec(data.id);

        // 描述区图片点击放大
        drawerBody.querySelectorAll('.ticket-description img').forEach(img => {
            img.onclick = () => window.open(img.src, '_blank');
            img.title = '点击查看大图';
        });
        // Enter 发送 / Shift+Enter 换行
        const commentTa = drawerBody.querySelector('#commentInput');
        if (commentTa) {
            commentTa.addEventListener('keydown', (e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    submitTicketComment(data.id);
                }
            });
        }
        // 打开：壳层走右侧工作台；否则走旧抽屉
        if (typeof adsShell !== 'undefined' && adsShell.isProjectShell()) {
            document.getElementById('ticketDrawer')?.classList.add('active');
            document.getElementById('drawerOverlay')?.classList.remove('active');
            adsShell.openRight({ tab: 'ticket', ticketId, split: false });
        } else {
            document.getElementById('drawerOverlay')?.classList.add('active');
            document.getElementById('ticketDrawer')?.classList.add('active');
            _applyDockedDrawerReserve();
        }
        // v0.19.x 启动进度区（首次拉数据 + 5s ticker 刷已用时）
        _startTicketActionProgress(ticketId);
        // 打开工单从顶部看基本信息；最大化/切 Tab 才恢复滚动，避免一进来就掉进时间轴
        _loadUnifiedTimeline(ticketId).finally(() => {
            if (!isCurrent()) return;
            ticketState.ticketDrawerScrollRestoring = false;
            const el = _ticketDrawerScrollEl();
            if (el) el.scrollTop = 0;
            const tid = _ticketDrawerScrollTicketId();
            if (tid && el) _ticketDrawerScrollPos[tid] = _ticketDrawerScrollSnapshot(el);
            if (canvasOrigin?.specLog) {
                const item = ticketState.lastTimelineItems?.find(i => i.id === canvasOrigin.specLog && i.ticket_id === ticketId);
                if (item) openSpecEvidence(ticketId, canvasOrigin.phase, item);
            }
        });
    } catch (e) {
        if (!isCurrent()) return;
        ticketState.ticketDrawerScrollRestoring = false;
        // 打开失败时清掉可能已加上的 Dock 占位，避免主区留白
        _clearDockedDrawerReserve();
        showToast(`加载工单失败: ${e.message}`, 'error');
    }
}

export {
    _applyPendingPackHighlight,
    _buildOpenSpecStampMini,
    _loadTicketOpenSpec,
    openTicketDrawer,
};
