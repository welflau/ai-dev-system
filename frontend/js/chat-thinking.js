import { showToast } from './agents.js';
import { api, originalApi, requestRaw } from './api.js';
import { openKnowledgeDocFromChat } from './chat-files.js';
import { toggleChatPanel } from './chat-panel.js';
import { abortChatStreaming } from './chat-sessions.js';
import { createRenderActions } from './dom/list-controls.js';
import { escHtml, escapeHtml } from './dom/text.js';
import { showProjectDetail, switchTab } from './navigation.js';
import { _formatKbSnippet } from './settings.js';
import { adsShell } from './shell.js';
import { chatState, projectState, ticketState } from './state.js';
import {
    _fmtDurationShort, _icebreakLaunchCards, _liveStreamIsWaiting, _stopTicketActionProgress,
    _waitingForModelHint, refreshIcebreakEnvStatus,
} from './ticket-artifacts.js';
import { openTicketDrawer } from './ticket-drawer.js';
import { _firstInputString } from './tool-labels.js';
import { openPathInExplorer } from './workspace-files.js';

// ==================== 思考面板 ====================

/** 格式化 AICR issues/suggestions 为 HTML */
function _formatAicrIssues(issues, suggestions) {
    const rows = [];
    (issues || []).forEach(i => {
        const color = i.severity === 'error' ? '#e53e3e' : '#d69e2e';
        rows.push(`<div class="ctp-aicr-issue"><span style="color:${color}">[${escapeHtml(i.rule)}]</span> ${escapeHtml(i.message)}</div>`);
    });
    (suggestions || []).forEach(s => {
        rows.push(`<div class="ctp-aicr-issue" style="opacity:.8"><span style="color:var(--ads-c-68d391)">[${escapeHtml(s.rule)}]</span> ${escapeHtml(s.message)}</div>`);
    });
    return rows.join('') || '（无内容）';
}

/**
 * 后台任务面板要开在哪：主舞台 Tab，还是聊天右侧的窄侧栏。
 *
 * 面板本身是**同一个 DOM**（#tasksSidePanel），只是被搬到不同宿主 —— 见
 * adsShell._mountTasksPane 的注释：那一堆 _refreshTasksPanel / _setTasksFilter
 * 都靠 id 找节点，克隆一份就会刷错那个。
 *
 * 默认走主舞台（用户明确要求「放到中间区域的 Tab 页」）；壳层没起来
 * （项目列表页、聊天全屏）时没有主舞台可用，自动退回侧栏。
 */
const _TASKS_HOST_KEY = 'ads.tasks.host';
function _tasksHostMode() {
    const pref = (() => { try { return localStorage.getItem(_TASKS_HOST_KEY); } catch { return null; } })();
    if (pref === 'side') return 'side';
    const shellUp = typeof adsShell !== 'undefined' && adsShell.isProjectShell()
        && !document.body.classList.contains('chat-fullscreen');
    return shellUp ? 'main' : 'side';
}

/** 让 ⇄ 钮的 tooltip 说清楚"按下去会去哪"，而不是含糊一个双向箭头 */
function _syncTasksHostBtn() {
    const btn = document.getElementById('tasksHostToggleBtn');
    if (!btn) return;
    const inMain = document.getElementById('tasksSidePanel')?.classList.contains('tasks-in-main-ws');
    btn.textContent = inMain ? '⇥' : '⇤';
    btn.title = inMain ? '移到右侧栏（与聊天并排）' : '移到中间 Tab 页';
}

/** 在主舞台 / 侧栏之间搬家（保留列表选中态，不重载） */
function _toggleTasksHost() {
    const toSide = _tasksHostMode() === 'main';
    try { localStorage.setItem(_TASKS_HOST_KEY, toSide ? 'side' : 'main'); } catch {}
    if (toSide) {
        adsShell.closeMainTab('tasks:panel');   // 内部会 evict 回侧栏原位
        _openTasksInSidePanel();
    } else {
        _closeTasksSidePanel({ keepFilter: true });
        adsShell.openMain({ type: 'tasks' });
    }
}

/** /tasks — 打开后台任务面板（默认主舞台 Tab，壳层不可用时退回侧栏）*/
async function _openTasksPanel() {
    const drawerOpen = document.getElementById('ticketDrawer')?.classList.contains('active');
    const openTid = ticketState.currentTimelineTicketId
        || (drawerOpen && ticketState.ticketProgressState?.ticketId)
        || '';
    if (openTid) {
        await _openTicketTasksPanel(openTid);
        return;
    }
    chatState.tasksTicketFilter = '';   // 全局 /tasks：清工单过滤，显示所有任务
    if (_tasksHostMode() === 'main') {
        adsShell.openMain({ type: 'tasks' });
        return;
    }
    _openTasksInSidePanel();
}

/** 侧栏形态：挤在聊天面板右边那条 400px */
function _openTasksInSidePanel() {
    const panel = document.getElementById('tasksSidePanel');
    const body = document.getElementById('chatPanelBody');
    if (!panel || !body) return;

    if (!chatState.chatPanelOpen) toggleChatPanel();

    // 面板可能还在主舞台里，先搬回来，否则它会显示在被隐藏的 host 里（= 看不见）
    if (typeof adsShell !== 'undefined') adsShell.evictTasksPane();

    panel.style.display = 'flex';
    body.classList.add('has-tasks-panel');
    _restoreTasksPanelWidth();
    _syncTasksHostBtn();
    _refreshTasksPanel();
}

/** 关闭侧栏形态（主舞台形态用 adsShell.closeMainTab）*/
function _closeTasksSidePanel({ keepFilter = false } = {}) {
    const panel = document.getElementById('tasksSidePanel');
    const body = document.getElementById('chatPanelBody');
    if (panel && !panel.classList.contains('tasks-in-main-ws')) panel.style.display = 'none';
    if (body) body.classList.remove('has-tasks-panel');
    if (!keepFilter) chatState.tasksTicketFilter = '';   // 清工单过滤态，避免串台到全局 /tasks
}

/** 面板右上角 ✕：两种形态都能关（不用管自己现在挂在哪） */
function _closeTasksSplitPane() {
    const panel = document.getElementById('tasksSidePanel');
    if (panel?.classList.contains('tasks-in-main-ws')) {
        chatState.tasksTicketFilter = '';
        adsShell.closeMainTab('tasks:panel');
        return;
    }
    _closeTasksSidePanel();
}

/** 工单过滤态：非空时后台任务面板只显示该工单的任务（编译/自测/playtest 等） */


/** 从工单聊天头部打开后台任务面板，筛选出当前工单的后台任务 */
async function _openTicketTasksPanel(ticketId) {
    if (!ticketId) return;
    chatState.tasksTicketFilter = ticketId;
    if (_tasksHostMode() === 'main') {
        adsShell.openMain({ type: 'tasks', ticketId });
    } else {
        _openTasksInSidePanel();
    }
    // 两条路径里的 _refreshTasksPanel 都是 fire-and-forget（挂载函数不是 async），
    // 这里补一次 **await**：openTaskFromLog 紧接着要读 _CLI_TASKS_MEM 找任务，
    // 不等就会读到空表，表现成"点了链接说找不到记录"。
    await _refreshTasksPanel();
}

// 内存 CLI 任务表（与后端 _CLI_TASKS 镜像，用于列表渲染）
const _CLI_TASKS_MEM = {};
  // 当前选中的任务 ID，独立存储避免 DOM 重渲染后丢失
  // 当前对话的 session key { key, label, seq }
let _cliSessionSeq = 0;         // 全局对话序号（每次发消息递增）

let _runningTicketTasksCount = 0;


/** 当前面板里的任务 / 分组，供「来源」「停止」按 id 回查，避免把整份 JSON 塞进 HTML */
const _TASKS_BY_ID = {};
let _TASKS_PANEL_GROUPS = {};

function _taskGroupKey(t) {
    if (!t) return '';
    if (t.type === 'ticket' || t.type === 'ci_build') {
        return t.project_id ? `project:${t.project_id}` : 'project:unknown';
    }
    return t.session_key || '';
}

function _taskGroupLabel(t) {
    if (!t) return '';
    if (t.type === 'ticket' || t.type === 'ci_build') {
        const name = t.project_name || (t.project_id ? String(t.project_id).slice(0, 8) : '');
        return name ? `项目 ${name}` : '其他项目';
    }
    return t.session_label || '';
}

function _taskSourceLabel(t) {
    if (!t) return '';
    if (t.project_name) return t.project_name;
    if (t.project_id) return String(t.project_id).slice(0, 8);
    if (t.type === 'cli_task') return t.session_label || '当前对话';
    return '';
}

function _taskStatusIsLive(s) {
    const st = String(s || '');
    if (['running', 'in_progress', 'executing'].includes(st)) return true;
    return /_in_progress$/.test(st);
}

function _ticketStatusIsStoppable(st) {
    const s = String(st || '');
    if (!s) return false;
    if (['cancelled', 'blocked', 'deployed', 'completed', 'done', 'success', 'error'].includes(s)) return false;
    if (/_ready$|_done$|_failed$|_rejected$|_passed$/.test(s)) return false;
    if (['pending', 'queued', 'todo', 'running', 'in_progress', 'executing', 'waiting_subtasks'].includes(s)) return true;
    return /_in_progress$/.test(s);
}

function _isSyntheticTicketRun(t) {
    if (!t || t.type !== 'cli_task') return false;
    const id = String(t.id || '');
    return id.startsWith('titk-') || t.session_key === 'ticket_tasks';
}

function _ticketIdForTask(t) {
    if (!t) return '';
    if (t.ticket_id) return t.ticket_id;
    if (t.type === 'ticket') return t.id || '';
    if (_isSyntheticTicketRun(t)) return chatState.tasksTicketFilter || '';
    return '';
}

function _markTicketRunStopped(ticketId) {
    if (!ticketId) return;
    window._TICKET_STOPPED = window._TICKET_STOPPED || {};
    window._TICKET_STOPPED[ticketId] = true;
    for (const t of Object.values(_CLI_TASKS_MEM)) {
        if (!t) continue;
        if (!_taskStatusIsLive(t.status) && t.status !== 'pending' && t.status !== 'queued') continue;
        if (t.ticket_id === ticketId || t.id === ticketId
            || (chatState.tasksTicketFilter === ticketId && _isSyntheticTicketRun(t))) {
            t.status = 'cancelled';
        }
    }
    const card = document.getElementById(`ticket-stream-${ticketId}`);
    if (card) {
        const dots = card.querySelector('.stream-dots');
        if (dots && dots.parentElement) dots.parentElement.textContent = '已停止';
    }
    try {
        if (ticketState.ticketProgressState?.ticketId === ticketId) _stopTicketActionProgress();
    } catch {}
}

function _taskFilterBucket(t) {
    const s = String(t?.status || '');
    if (['running', 'in_progress', 'executing', 'pending', 'queued', 'todo', 'waiting_subtasks'].includes(s)
        || s.endsWith('_in_progress')) return 'running';
    if (s === 'success') return 'success';
    if (s === 'error' || s === 'failed' || s === 'cancelled' || s === 'blocked') return 'error';
    return 'other';
}

function _taskMatchesFilter(t, filter) {
    if (!filter || filter === 'all') return true;
    return _taskFilterBucket(t) === filter;
}

function _updateTasksFilterCounts(tasks) {
    const list = Array.isArray(tasks) ? tasks : [];
    const counts = { all: list.length, running: 0, success: 0, error: 0 };
    for (const t of list) {
        const b = _taskFilterBucket(t);
        if (counts[b] != null) counts[b]++;
    }
    document.querySelectorAll('.tasks-tab[data-filter]').forEach(btn => {
        let el = btn.querySelector('.tasks-tab-count');
        if (!el) {
            el = document.createElement('span');
            el.className = 'tasks-tab-count';
            btn.appendChild(el);
        }
        el.textContent = String(counts[btn.dataset.filter] ?? 0);
    });
}

function _taskCanStop(t) {
    if (!t) return false;
    const st = t.status || '';
    if (t.type === 'ticket') return _ticketStatusIsStoppable(st);
    if (t.type === 'ci_build') return st === 'running' || st === 'pending';
    if (t.type === 'cli_task') return st === 'running' || st === 'in_progress' || st === 'executing';
    return false;
}

function _taskRowDataAttrs(t) {
    return `data-task-id="${escapeHtml(t.id || '')}" data-task-type="${escapeHtml(t.type || '')}" `
        + `data-project-id="${escapeHtml(t.project_id || '')}" data-project-name="${escapeHtml(t.project_name || '')}" `
        + `data-ticket-id="${escapeHtml(t.ticket_id || (t.type === 'ticket' ? t.id : '') || '')}" `
        + `data-task-title="${escapeHtml(t.title || '')}" data-task-status="${escapeHtml(t.status || '')}" `
        + `data-task-elapsed="${escapeHtml(t.elapsed || '')}"`;
}

function _taskFromRow(row) {
    if (!row || !row.dataset) return null;
    const id = row.dataset.taskId;
    if (!id) return null;
    const cached = _TASKS_BY_ID[id] || _CLI_TASKS_MEM[id];
    if (cached) return cached;
    return {
        id,
        type: row.dataset.taskType || '',
        project_id: row.dataset.projectId || '',
        project_name: row.dataset.projectName || '',
        ticket_id: row.dataset.ticketId || '',
        title: row.dataset.taskTitle || '',
        status: row.dataset.taskStatus || '',
        elapsed: row.dataset.taskElapsed || '',
    };
}

function _taskLookup(taskIdOrEl) {
    if (taskIdOrEl && typeof taskIdOrEl === 'object') {
        if (taskIdOrEl.nodeType) {
            const row = taskIdOrEl.closest ? (taskIdOrEl.closest('.tasks-panel-item') || taskIdOrEl) : taskIdOrEl;
            return _taskFromRow(row);
        }
        if (taskIdOrEl.id) return _TASKS_BY_ID[taskIdOrEl.id] || _CLI_TASKS_MEM[taskIdOrEl.id] || taskIdOrEl;
        return null;
    }
    const id = String(taskIdOrEl || '');
    if (!id) return null;
    const cached = _TASKS_BY_ID[id] || _CLI_TASKS_MEM[id];
    if (cached) return cached;
    const esc = (typeof CSS !== 'undefined' && CSS.escape) ? CSS.escape(id) : id.replace(/"/g, '\\"');
    return _taskFromRow(document.querySelector(`.tasks-panel-item[data-task-id="${esc}"]`));
}

function _taskSourceHtml(controls, t) {
    const label = _taskSourceLabel(t);
    if (!label || !t || !t.id) return '';
    return `<button type="button" class="cto-source-btn" title="打开来源项目 / 工单"
        ${controls.click(() => _openTaskSource(t.id))}>来源 · ${_escHtmlSafe(label)}</button>`;
}

function _taskStopHtml(controls, t) {
    if (!_taskCanStop(t) || !t || !t.id) return '';
    return `<button type="button" class="cto-stop-btn" title="停止这条任务"
        ${controls.click(() => _stopBackgroundTask(t.id))}>⏹ 停止</button>`;
}

async function _openTaskSource(taskId) {
    const t = _taskLookup(taskId);
    if (!t) {
        showToast('找不到这条任务的来源', 'warning');
        return;
    }
    if ((t.type === 'ticket' || t.type === 'ci_build') && t.project_id) {
        showProjectDetail(t.project_id);
        const tid = t.id;
        const goCi = t.type === 'ci_build';
        setTimeout(() => {
            if (goCi) switchTab('cicd');
            else {
                switchTab('board');
                openTicketDrawer(tid);
            }
        }, 400);
        return;
    }
    if (t.project_id && t.project_id !== projectState.currentProjectId) {
        showProjectDetail(t.project_id);
        return;
    }
    showToast('来源是当前对话里的工具调用', 'info');
}

async function _openTaskGroupSource(grpKey) {
    const grp = _TASKS_PANEL_GROUPS[grpKey];
    if (!grp) return;
    const sample = (grp.items || [])[0];
    if (sample && sample.id) return _openTaskSource(sample.id);
    if (grp.project_id) {
        showProjectDetail(grp.project_id);
        setTimeout(() => switchTab('board'), 400);
    }
}

async function _stopBackgroundTask(taskId, opts) {
    const skipConfirm = !!(opts && opts.skipConfirm);
    const t = _taskLookup(taskId);
    if (!t) {
        showToast('找不到这条任务', 'warning');
        return false;
    }
    if (!_taskCanStop(t)) {
        showToast('该任务已结束', 'info');
        return false;
    }
    const src = _taskSourceLabel(t) || '未知来源';
    if (!skipConfirm) {
        const kind = t.type === 'ticket' ? '工单' : t.type === 'ci_build' ? 'CI 构建' : '后台任务';
        const extra = t.type === 'ticket' ? '\n只取消状态，不会回滚代码。' : '';
        if (!confirm(`停止${kind}「${t.title || t.id}」？\n来源：${src}${extra}`)) return false;
    }
    try {
        if (t.type === 'ticket' || _isSyntheticTicketRun(t)) {
            const pid = t.project_id || projectState.currentProjectId || '';
            const tid = _ticketIdForTask(t);
            if (!pid) throw new Error('工单缺少 project_id');
            if (!tid) throw new Error('找不到对应工单');
            await api(`/projects/${encodeURIComponent(pid)}/tickets/${encodeURIComponent(tid)}`, { method: 'DELETE' });
            t.status = 'cancelled';
            _markTicketRunStopped(tid);
        } else if (t.type === 'ci_build') {
            if (!t.project_id) throw new Error('构建缺少 project_id');
            await api(`/projects/${encodeURIComponent(t.project_id)}/ci/builds/${encodeURIComponent(t.id)}/cancel`, { method: 'POST' });
            t.status = 'cancelled';
        } else {
            if (typeof chatState.chatSending !== 'undefined' && chatState.chatSending && typeof abortChatStreaming === 'function') {
                abortChatStreaming();
                chatState.chatSending = false;
            }
            const pid = t.project_id || projectState.currentProjectId || '';
            const cancelUrl = pid
                ? `/projects/${encodeURIComponent(pid)}/chat/cli-tasks/${encodeURIComponent(t.id)}/cancel`
                : `/chat/cli-tasks/${encodeURIComponent(t.id)}/cancel`;
            try {
                await api(cancelUrl, { method: 'POST' });
            } catch (e) {
                // 对话里的工具调用没有托管进程：中止流式请求后本地标停即可
                if (chatState.chatSending) throw e;
            }
            if (_CLI_TASKS_MEM[t.id]) _CLI_TASKS_MEM[t.id].status = 'cancelled';
            t.status = 'cancelled';
        }
        if (!skipConfirm) showToast('已停止', 'info');
        _refreshTasksPanel();
        return true;
    } catch (e) {
        showToast(`停止失败: ${e.message}`, 'error');
        return false;
    }
}

async function _stopTaskGroup(grpKey) {
    const grp = _TASKS_PANEL_GROUPS[grpKey];
    if (!grp) return;
    const items = (grp.items || []).filter(_taskCanStop);
    if (!items.length) {
        showToast('本组没有可停止的任务', 'info');
        return;
    }
    const ticketItems = items.filter(t => t.type === 'ticket');
    const pid = grp.project_id || (ticketItems[0] && ticketItems[0].project_id) || '';
    const label = grp.label || _taskSourceLabel(items[0]) || '本组';
    if (pid && ticketItems.length) {
        if (!confirm(`停止「${label}」当前排队和执行中的工单？\n列表里可能只显示前几条，会把该项目同类在途工单全部取消（不回滚代码）。`)) return;
        try {
            const res = await api(`/projects/${encodeURIComponent(pid)}/tickets/cancel-active`, { method: 'POST' });
            const n = res?.cancelled ?? ticketItems.length;
            showToast(`已取消 ${n} 张工单`, 'info');
        } catch (e) {
            showToast(`全部停止失败: ${e.message}`, 'error');
            return;
        }
        const rest = items.filter(t => t.type !== 'ticket');
        for (const t of rest) await _stopBackgroundTask(t.id, { skipConfirm: true });
        _refreshTasksPanel();
        return;
    }
    if (!confirm(`停止「${label}」中的 ${items.length} 条任务？`)) return;
    let n = 0;
    for (const t of items) {
        if (await _stopBackgroundTask(t.id, { skipConfirm: true })) n++;
    }
    showToast(`已停止 ${n} 条`, 'info');
    _refreshTasksPanel();
}

function _getRunningTasksCount() {
    const cliRunning = Object.values(_CLI_TASKS_MEM).filter(
        t => t && _taskStatusIsLive(t.status)
    ).length;
    const bgTickets = Math.max(_runningTicketTasksCount, chatState.runningMetricsProcessing);
    return cliRunning + bgTickets;
}

let _icebreakRefreshTimer = null;

function _scheduleIcebreakEnvRefresh() {
    if (_icebreakRefreshTimer) clearTimeout(_icebreakRefreshTimer);
    _icebreakRefreshTimer = setTimeout(() => {
        _icebreakRefreshTimer = null;
        if (typeof _icebreakLaunchCards !== 'object' || !_icebreakLaunchCards) return;
        for (const cardId of Object.keys(_icebreakLaunchCards)) {
            if (document.getElementById(cardId)) {
                refreshIcebreakEnvStatus(cardId, false);
            }
        }
    }, 500);
}

function _updateRunningTasksPill() {
    _scheduleIcebreakEnvRefresh();
    const bar = document.getElementById('chatRunningTasksBar');
    const label = document.getElementById('chatRunningTasksLabel');
    const pill = document.getElementById('chatRunningTasksPill');
    if (!bar || !label) return;
    const count = _getRunningTasksCount();
    if (count <= 0) {
        bar.style.display = 'none';
        return;
    }
    bar.style.display = 'flex';
    label.textContent = `${count} Task${count > 1 ? 's' : ''}`;
    if (pill) {
        const runningTitles = Object.values(_CLI_TASKS_MEM)
            .filter(t => t && _taskStatusIsLive(t.status))
            .map(t => t.title || t.tool || 'Task');
        pill.title = runningTitles.length
            ? `后台运行中：${runningTitles.join('、')}（点击打开 /tasks 面板）`
            : `有 ${count} 个后台任务正在执行（点击打开 /tasks 面板）`;
    }
}

function _settleRunningSessionCliTasks() {
    const curKey = chatState.cliCurrentSession?.key || '';
    let changed = false;
    for (const t of Object.values(_CLI_TASKS_MEM)) {
        if (t && t.status === 'running' && t.tool !== 'run_command' && !String(t.id || '').startsWith('rc_') && (!curKey || t.session_key === curKey)) {
            t.status = 'success';
            changed = true;
        }
    }
    _updateRunningTasksPill();
    if (changed) _refreshTasksPanel();
}

async function _syncRunningCliTasksForProject(pid) {
    try {
        const cliUrl = pid ? `/projects/${encodeURIComponent(pid)}/chat/cli-tasks` : `/chat/cli-tasks`;
        const cliResp = await api(cliUrl);
        if ((pid || null) !== (projectState.currentProjectId || null)) return;
        const list = (cliResp?.tasks || []).map(t => ({ ...t, type: 'cli_task' }));
        for (const t of list) {
            const outputText = Array.isArray(t.output_lines) ? t.output_lines.join('\n') : (t.output || '');
            if (!_CLI_TASKS_MEM[t.id]) {
                _CLI_TASKS_MEM[t.id] = { ...t, output: outputText };
            } else {
                if (outputText.length >= (_CLI_TASKS_MEM[t.id].output || '').length) {
                    _CLI_TASKS_MEM[t.id].output = outputText;
                }
                if (t.status) _CLI_TASKS_MEM[t.id].status = t.status;
            }
        }
        _updateRunningTasksPill();
    } catch (_) {}
}

/** 切换项目 / 切换历史会话时调用：清空内存任务表，避免上一个 context 的任务串台 */
function _cliClearMem() {
    for (const k in _CLI_TASKS_MEM) delete _CLI_TASKS_MEM[k];
    for (const k in _TASKS_BY_ID) delete _TASKS_BY_ID[k];
    _TASKS_PANEL_GROUPS = {};
    chatState.cliActiveTaskId = '';
    chatState.cliCurrentSession = null;
    _runningTicketTasksCount = 0;
    _updateRunningTasksPill();
    const outputEl = document.getElementById('tasksPanelOutput');
    if (outputEl) outputEl.textContent = '选择任务查看输出';
    setTimeout(() => {
        _syncRunningCliTasksForProject(projectState.currentProjectId);
        if (document.getElementById('tasksPanelList')) _refreshTasksPanel();
    }, 50);
}

/** 每次发送新对话时调用，生成新 session 分组
 *  key 先用本地临时值占位：tool_start 可能早于 turn_begin 到达（理论上不会，
 *  但流式事件顺序不值得赌），有个非空 key 就不会掉进「按时间间隔切组」的分支。
 *  turn_begin 一到就被 _cliSessionAdoptTurnId 换成后端的 turn_id。 */
function _cliSessionBegin(labelHint) {
    _cliSessionSeq++;
    chatState.cliCurrentSession = {
        key: `sess_${Date.now()}`,
        label: labelHint ? labelHint.slice(0, 30) : `对话 ${_cliSessionSeq}`,
        seq: _cliSessionSeq,
    };
}

/** 用后端下发的 turn_id 替换本轮分组 key（含已登记任务的回填） */
function _cliSessionAdoptTurnId(turnId) {
    if (!turnId || !chatState.cliCurrentSession) return;
    const old = chatState.cliCurrentSession.key;
    if (old === turnId) return;
    chatState.cliCurrentSession.key = turnId;
    for (const t of Object.values(_CLI_TASKS_MEM)) {
        if (t.session_key === old) t.session_key = turnId;
    }
}

function _cliTaskRegister(taskId, title, tool, status, input) {
    const now = new Date();
    const ts = now.toTimeString().slice(0, 8); // HH:MM:SS
    const created_at = now.toISOString();
    // 从 input 提取有意义的指令摘要（跳过嵌套对象，避免 "[object Object]"）
    const cmd = _firstInputString(input);
    _CLI_TASKS_MEM[taskId] = {
        id: taskId, type: 'cli_task', title, tool, status, output: '', duration_ms: 0,
        ts, created_at, cmd: String(cmd),
        session_key:   chatState.cliCurrentSession?.key   || '',
        session_label: chatState.cliCurrentSession?.label || '',
        session_seq:   chatState.cliCurrentSession?.seq   || 0,
    };
    _updateRunningTasksPill();
    _injectCliTaskToPanel(taskId);
}

function _cliTaskUpdate(taskId, status, output, duration_ms) {
    const t = _CLI_TASKS_MEM[taskId];
    if (t) { t.status = status; t.output = output; t.duration_ms = duration_ms; }
    _updateRunningTasksPill();
    // 更新列表项状态图标
    // 列表里直接更新图标（不重渲染，避免闪烁）
    const listEl = document.getElementById('tasksPanelList');
    if (listEl) {
        const item = listEl.querySelector(`[data-task-id="${taskId}"]`);
        if (item) {
            const icon = item.querySelector('span:first-child');
            if (icon) icon.textContent = status === 'error' ? '❌' : '✅';
        } else {
            // 任务项还不在列表里（_refreshTasksPanel 还没跑过），重建列表
            _refreshTasksPanel();
        }
    }
    // 若该任务当前被选中，刷新右侧输出
    const outputEl = document.getElementById('tasksPanelOutput');
    if (outputEl && chatState.cliActiveTaskId === taskId) {
        _renderCliTaskOutput(taskId, outputEl);
    }
}

/** 从思考面板跳转到后台任务面板并选中对应任务 */
function _jumpToCliTask(taskId) {
    _openTasksPanel();
    // 等面板渲染完再选中
    setTimeout(() => {
        const t = _CLI_TASKS_MEM[taskId];
        if (!t) return;
        chatState.cliActiveTaskId = taskId;
        // 高亮列表项
        document.querySelectorAll('.tasks-panel-item').forEach(el => {
            el.style.background = el.dataset.taskId === taskId ? 'var(--bg-elevated)' : '';
            el.style.borderLeft = el.dataset.taskId === taskId ? '2px solid var(--primary)' : '';
        });
        // 滚动到选中项
        const item = document.querySelector(`.tasks-panel-item[data-task-id="${taskId}"]`);
        item?.scrollIntoView({ block: 'nearest' });
        // 渲染输出
        const outputEl = document.getElementById('tasksPanelOutput');
        if (outputEl) _renderCliTaskOutput(taskId, outputEl);
    }, 80);
}

/** 当前屏上那份输出的原文（复制 / 显示全部回查用），单槽 */
let _taskOutputShown = { taskId: '', text: '', foldJson: true };

/**
 * 后台任务输出区的**统一**渲染入口。
 *
 * 为什么要统一：_selectTaskItem 有四个分支，只有 cli_task 走了下面这套格式化，
 * 另外三个（ticket / ci_build / 兜底 JSON）直接 `outputEl.textContent = '…\n…'`。
 * 而 #tasksPanelOutput 是个普通 div，**没有 white-space:pre-wrap** ——
 * 于是 \n 全被折成空格，4000 字符的 UBT/package 日志糊成一整段，
 * 49 行输出看起来像一堵墙（截图见 dev-notes/2026-09-19_02）。
 *
 * 注意：**别**给 #tasksPanelOutput 加 pre-wrap 来"一行修好"。
 * 下面 innerHTML 的模板里 div 之间有换行和缩进，父元素一旦 pre-wrap，
 * 那些换行会变成可见空行，每条日志中间多出一片空白。
 * 换行必须由 .cto-line 自己的 pre-wrap 负责 —— 所以四个分支一律走这里，
 * 顺带都拿到错误着色 / JSON 折叠 / 长输出截断 / 复制按钮。
 *
 * @param {object} o
 *   taskId       复制 / 显示全部要回查原文
 *   status       running / success / error / failed（其他值按"完成"处理）
 *   statusLabel  覆盖默认文案（工单状态不是 running/success 那套）
 *   durationText 括号里那段，'412811ms' / '36 天前' / ''
 *   cmd          命令行，显示在 header 右侧（单行省略）
 *   text         输出正文，保留 \n
 *   maxLines     默认只渲染最后 N 行，其余折起来
 *   foldJson     整段 JSON 是否折成 <details>（兜底分支要关掉，否则啥也看不见）
 */
function _renderTaskOutput(outputEl, o) {
    const controls = createRenderActions();
    if (!outputEl) return;
    const { taskId = '', status = '', statusLabel = '', durationText = '',
            cmd = '', text = '', maxLines = 25, foldJson = true,
            task = null, hintHtml = '' } = o || {};
    const sourceHtml = task ? _taskSourceHtml(controls, task) : '';
    const actionsHtml = task ? _taskStopHtml(controls, task) : '';

    // 单槽缓存原文：复制 / 显示全部要用。ticket 与 ci_build 类任务不在
    // _CLI_TASKS_MEM 里，回查不到；同时只有一份输出在屏上，存一份就够（也不会涨）
    _taskOutputShown = { taskId, text, foldJson };

    const cls = (status === 'running' || status === 'in_progress' || status === 'executing' || status === 'pending' || status === 'queued') ? 'running'
              : /^(error|failed|blocked)$/.test(status) ? 'error'
              : status === 'cancelled' ? 'error' : 'done';
    const icon = cls === 'running' ? '🔄' : (status === 'cancelled' ? '⏹' : (cls === 'error' ? '❌' : '✓'));
    const label = statusLabel || (cls === 'running' ? '运行中…' : status === 'cancelled' ? '已停止' : cls === 'error' ? '失败' : '完成');
    const statusHtml = `<span class="cto-status ${cls}">${icon} ${_escHtmlSafe(label)}`
        + `${durationText ? ` (${_escHtmlSafe(durationText)})` : ''}</span>`;

    const cmdHtml = cmd ? `<div class="cto-cmd" title="${_escHtmlSafe(cmd)}">$ ${_escHtmlSafe(cmd)}</div>` : '';
    const copyBtn = taskId
        ? `<button class="cto-copy-btn" ${controls.click(() => _cliOutputCopyAll(taskId))} title="复制全部输出">⎘</button>`
        : '';

    const allLines = text ? text.split('\n') : [];
    const hiddenCount = Math.max(0, allLines.length - maxLines);
    const truncHtml = hiddenCount > 0 ? `<div class="cto-trunc" id="cto-trunc-${_escHtmlSafe(taskId)}">
            <span>⋯ 隐藏了前 ${hiddenCount} 行</span>
            <button ${controls.click(() => _cliOutputShowAll(taskId))}>显示全部</button>
        </div>` : '';
    const linesHtml = _formatCliLines(
        hiddenCount > 0 ? allLines.slice(-maxLines) : allLines, taskId, foldJson);

    controls.mount(outputEl, `
        <div class="cto-header">${statusHtml}${sourceHtml}${cmdHtml}${actionsHtml}${copyBtn}</div>
        ${hintHtml || ''}
        <div class="cto-body" id="cto-body-${_escHtmlSafe(taskId)}">
            ${truncHtml}
            ${linesHtml}
        </div>`);
}

function _cliTaskHintHtml(t) {
    if ((window._currentDrawerTicketStatus || '') === 'blocked') {
        return '<div class="cto-hint is-zombie">工单已阻塞。原因在工单最上面的说明卡，不是后台没刷。</div>';
    }
    if (!t || t.status !== 'running') {
        if (t && /_ready$/.test(window._currentDrawerTicketStatus || '')) {
            return '<div class="cto-hint is-wait">人审节点：工单最上面有确认卡。确认后才会继续跑。这里只保留当时的输出。</div>';
        }
        return '';
    }
    const last = t._lastLiveAt || Date.parse(t.created_at || '') || 0;
    const silence = Math.max(0, Date.now() - last);
    const waitingText = _liveStreamIsWaiting(t.output || '');
    let msg = '';
    let cls = 'cto-hint';
    if (/_ready$/.test(window._currentDrawerTicketStatus || '')) {
        msg = '人审节点：工单最上面有确认卡。确认后才会继续跑。';
        cls += ' is-wait';
    } else if (waitingText) {
        msg = _waitingForModelHint(t.created_at);
        cls += ' is-wait';
    } else if (silence >= 300_000) {
        msg = `已经 ${_fmtDurationShort(silence)} 没有新输出。不像是安静生成，更像卡住了。可停掉后重跑，或继续等一会儿。`;
        cls += ' is-zombie';
    } else if (silence >= 60_000) {
        msg = `已经 ${_fmtDurationShort(silence)} 没有新输出。模型可能还在想，新内容会追加在底部。`;
        cls += ' is-wait';
    } else {
        msg = '正在实时输出。下面是思考/工具日志，新内容会追加在底部。';
        cls += ' is-info';
    }
    return `<div class="${cls}">${_escHtmlSafe(msg)}</div>`;
}

function _runningSyntheticTicketTask(ticketId) {
    if (!ticketId) return null;
    const all = Object.values(_CLI_TASKS_MEM).filter(t => t && t.status === 'running');
    return all.find(t => t.ticket_id === ticketId && _isSyntheticTicketRun(t))
        || (chatState.tasksTicketFilter === ticketId ? all.find(t => _isSyntheticTicketRun(t)) : null)
        || all.find(t => t.ticket_id === ticketId)
        || null;
}

function _applyTicketLiveStreamToTasks(ticketId, fullBuf) {
    const rt = _runningSyntheticTicketTask(ticketId);
    if (!rt) return;
    if (!rt._baseHeader) {
        rt._baseHeader = (rt.output || '').split(/\n*── 实时思考流/)[0]
            .replace(/（正在调用模型.*$/, '').trimEnd();
    }
    const waiting = _liveStreamIsWaiting(fullBuf);
    const body = waiting
        ? _waitingForModelHint(rt.created_at)
        : `── 实时思考流（持续累加） ──\n${fullBuf}`;
    rt.output = `${rt._baseHeader}\n\n${body}`.trim();
    rt._lastLiveAt = Date.now();
    if (!window._cliTaskRenderTimer) {
        window._cliTaskRenderTimer = setTimeout(() => {
            window._cliTaskRenderTimer = null;
            const outEl = document.getElementById('tasksPanelOutput');
            if (outEl && chatState.cliActiveTaskId === rt.id) _renderCliTaskOutput(rt.id, outEl);
        }, 120);
    }
}

function _renderCliTaskOutput(taskId, outputEl) {
    const t = _CLI_TASKS_MEM[taskId];
    if (!t) { outputEl.innerHTML = '<span style="color:var(--text-muted)">任务不存在</span>'; return; }

    let text = t.output || (Array.isArray(t.output_lines) ? t.output_lines.join('\n') : '');

    _renderTaskOutput(outputEl, {
        taskId,
        status: t.status,
        durationText: t.duration_ms ? `${t.duration_ms}ms` : '',
        cmd: t.cmd || '',
        text,
        maxLines: t.status === 'running' ? 300 : 80,
        task: t,
        hintHtml: _cliTaskHintHtml(t),
    });

    // 流式情况下自动滚底
    if (t.status === 'running') outputEl.scrollTop = outputEl.scrollHeight;
}

/** 格式化一批行：JSON 折叠 + URL 高亮 + 错误着色
 *  foldJson=false 时整段当普通行渲染 —— 兜底分支传的本来就是一整块 JSON，
 *  折起来的话屏幕上只剩一行 summary，等于什么都没显示 */
function _formatCliLines(lines, taskId, foldJson = true) {
    const parts = [];
    let jsonBuf = [];
    let jsonDepth = 0;

    if (!foldJson) return lines.map(l => _colorLine(l)).join('');

    const flushJson = () => {
        if (!jsonBuf.length) return;
        // 先把待处理的行拿出来再清空 —— 原来是 `jsonBuf = []` 写在 try 之前，
        // catch 里 `jsonBuf.map(...)` 就在**空数组**上跑，于是"看起来像 JSON 但
        // 解析不过"的行被**静默丢掉**。UE 打包日志每行都以 `[package]` 开头，
        // 一律命中 `[` 开头的 JSON 探测，18 行只渲染出 12 行、70 行只剩 15 行。
        const pending = jsonBuf;
        jsonBuf = []; jsonDepth = 0;
        try {
            const parsed = JSON.parse(pending.join('\n'));
            const preview = JSON.stringify(parsed).slice(0, 80);
            const uid = 'j' + Math.random().toString(36).slice(2, 8);
            parts.push(`<details class="cto-json" id="${uid}">
                <summary class="cto-json-sum">{ } <span class="cto-json-preview">${_escHtmlSafe(preview)}…</span></summary>
                <pre class="cto-json-body">${_escHtmlSafe(JSON.stringify(parsed, null, 2))}</pre>
            </details>`);
        } catch {
            // 不是合法 JSON，当普通行处理
            parts.push(...pending.map(l => _colorLine(l)));
        }
    };

    for (const line of lines) {
        const trimmed = line.trim();
        // JSON 探测：以 { 或 [ 开头。
        // `[package] 入参 …` 这类日志前缀也会命中，但解析失败会回退成普通行，
        // 所以探测宽松没关系 —— **前提是** flushJson 的 catch 真能拿到原始行。
        if (jsonDepth === 0 && (trimmed.startsWith('{') || trimmed.startsWith('['))) {
            jsonBuf = [line];
            jsonDepth = (trimmed.match(/[{[]/g) || []).length - (trimmed.match(/[}\]]/g) || []).length;
            if (jsonDepth <= 0) { flushJson(); }
        } else if (jsonDepth > 0) {
            jsonBuf.push(line);
            jsonDepth += (trimmed.match(/[{[]/g) || []).length - (trimmed.match(/[}\]]/g) || []).length;
            if (jsonDepth <= 0) { flushJson(); }
        } else {
            parts.push(_colorLine(line));
        }
    }
    if (jsonBuf.length) flushJson();
    return parts.join('');
}

const _URL_RE = /https?:\/\/[^\s"'<>)]+/g;

const _ANSI_RE = /\x1b\[[0-9;]*[a-zA-Z]/g;

function _colorLine(line) {
    const clean = String(line || '').replace(_ANSI_RE, '');
    const lower = clean.toLowerCase();
    let cls = '';
    if (/\b(error|exception|fatal|failed|traceback)\b/.test(lower)) cls = 'cto-line-error';
    else if (/\b(warning|warn)\b/.test(lower)) cls = 'cto-line-warn';
    else if (/\b(success|completed|done|passed|ok)\b/.test(lower)) cls = 'cto-line-ok';

    const escaped = _escHtmlSafe(clean).replace(_URL_RE, m =>
        `<a href="${m}" target="_blank" class="cto-url">${m}</a>`
    );
    return `<div class="cto-line ${cls}">${escaped || ' '}</div>`;
}

function _escHtmlSafe(str) {
    return String(str).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}

/** 取当前输出区那份原文；优先内存任务表，回退单槽缓存
 *  （ticket / ci_build 类任务不在 _CLI_TASKS_MEM 里，只有单槽缓存有它们的原文） */
function _taskOutputText(taskId) {
    const t = _CLI_TASKS_MEM[taskId];
    if (t) return t.output || (Array.isArray(t.output_lines) ? t.output_lines.join('\n') : '');
    if (_taskOutputShown.taskId === taskId) return _taskOutputShown.text || '';
    return '';
}

function _cliOutputCopyAll(taskId) {
    const text = _taskOutputText(taskId);
    if (!text) return;
    navigator.clipboard?.writeText(text).then(() => showToast('已复制', 'success'));
}

function _cliOutputShowAll(taskId) {
    const text = _taskOutputText(taskId);
    const bodyEl = document.getElementById(`cto-body-${taskId}`);
    if (!bodyEl) return;
    const foldJson = _taskOutputShown.taskId === taskId ? _taskOutputShown.foldJson : true;
    bodyEl.innerHTML = _formatCliLines(text.split('\n'), taskId, foldJson);
}

function _keepTicketLiveTaskSelection() {
    const t = _CLI_TASKS_MEM[chatState.cliActiveTaskId];
    if (!t) return false;
    if (t.status === 'running' && (_isSyntheticTicketRun(t) || t.ticket_id)) return true;
    if (chatState.tasksTicketFilter && t.status === 'running') return true;
    return false;
}

function _injectCliTaskToPanel(taskId) {
    const keepId = _keepTicketLiveTaskSelection() ? chatState.cliActiveTaskId : '';
    // 重渲染列表（含新任务）
    _refreshTasksPanel();
    const outputEl = document.getElementById('tasksPanelOutput');
    if (!outputEl) return;
    // 工单正在跑时，gitcommit / ghpush 只进列表，不抢走正在看的思考流。
    if (keepId && (_CLI_TASKS_MEM[keepId] || keepId === chatState.cliActiveTaskId)) {
        chatState.cliActiveTaskId = keepId;
        if (_CLI_TASKS_MEM[keepId]) _renderCliTaskOutput(keepId, outputEl);
        return;
    }
    chatState.cliActiveTaskId = taskId;
    _renderCliTaskOutput(taskId, outputEl);
}

/**
 * logId → taskId 的索引，由 _buildTicketTasksFromLogs 每次建表时**顺带**产出。
 *
 * 为什么要有它：日志条目上那个「📟 后台记录」链接得知道自己有没有对应任务。
 * 一开始是手写一份判据去"预测"建表规则，结果判据和规则各写各的，
 * 规则漏收 UE 那几类日志时判据跟着漏，截图里 UBT 编译那条就没有链接。
 * 现在改成**查索引**：建表时把 log.id 记下来，链接只认索引里有的 ——
 * 判据不可能再和规则脱节，因为压根没有第二份判据了。
 *
 * key = 工单 id，value = { [logId]: taskId }
 */
const _TICKET_TASK_INDEX = {};

/**
 * 后端标注的 logId → 真命令记录 id（ticket_command_log.id，形如 TCMD-...）。
 * 由 timeline 接口的 `_task_ref` 字段填充（tickets.py::_annotate_task_refs）。
 *
 * 和 _TICKET_TASK_INDEX 的区别：那个是**前端拿日志现编**的伪任务（id `titk-*`），
 * 点开只有日志自己那句散文；这个指向库里真实跑过的那条命令 —— 真 argv、cwd、
 * exit_code、完整输出。有真记录就优先用真的。
 *
 * key = 工单 id，value = { [logId]: recordId }
 */
const _TICKET_CMD_REF = {};

function _detailTaskId(log) {
    try {
        const d = log._detail
            || (typeof log.detail === 'string' ? JSON.parse(log.detail || '{}') : (log.detail || {}));
        return (d && d.task_id) ? String(d.task_id) : '';
    } catch {
        return '';
    }
}

/** 这条日志在后台任务面板里有没有对应记录（查索引，不猜规则） */
function _logTaskId(log) {
    if (!log || !log.id) return '';
    const tid = log.ticket_id || ticketState.currentTimelineTicketId || '';
    // 后端标的真记录优先；拿不到才回落到前端合成的伪任务（旧工单没有真记录，
    // 40035 条历史日志全靠它，不能删）
    const ref = log._task_ref || (_TICKET_CMD_REF[tid] || {})[log.id];
    if (ref) return ref;
    // command_record_hook / record_traced_command / skill_step 把 TCMD id 写在 detail.task_id
    const fromDetail = _detailTaskId(log);
    if (fromDetail) return fromDetail;
    return (_TICKET_TASK_INDEX[tid] || {})[log.id] || '';
}

/**
 * ticket_command_log 的一行 → 后台任务面板的任务项。
 *
 * 刻意映射成 **type:'cli_task'** 而不是新开一个 type：这样 _selectTaskItem
 * 的 cli_task 分支、_renderTaskOutput、_formatCliLines、_colorLine、
 * 「复制 / 显示全部」按钮、整套 CSS 全部零改动复用。新 type 意味着把这些
 * 全再写一遍，然后两份渲染各自演化。
 */
function _recordToTask(r) {
    const head = r.status === 'timeout' ? `⏱ 超时（exit=${r.exit_code}）`
               : r.status === 'error' ? `✗ 失败（exit=${r.exit_code}）`
               : `✓ exit=${r.exit_code}`;
    const lines = [`$ ${r.command || ''}`];
    if (r.cwd) lines.push(`  @ ${r.cwd}`);
    lines.push(head, '');
    lines.push(r.output || '(无输出)');
    if (r.truncated) lines.push('', `… 输出已截断（原文 ${r.output_bytes} 字节）`);
    return {
        id: r.id,
        type: 'cli_task',
        title: r.tool || 'command',
        tool: r.tool || 'command',
        status: r.status === 'success' ? 'success' : 'error',
        output: lines.join('\n'),
        cmd: r.command || '',
        duration_ms: r.duration_ms || 0,
        created_at: r.created_at,
        ts: r.created_at ? String(r.created_at).slice(11, 19) : '',
        session_key: 'ticket_commands',
        session_label: '工单命令记录',
    };
}

/**
 * 把工单日志合成为后台任务面板的任务项（cli_task 风格）。
 *
 * 收哪些日志（按真实数据定，不是按 action 名字想当然）：
 *   · tool_start + tool_done  → 配对成一次工具执行（全库仅 43 条，早期形态）
 *   · complete 带 command/exit_code → UE 的 UBT 编译 / Playtest。**没有文件产出**，
 *     所以不能拿"有没有文件"当门槛 —— 之前就是这么漏掉截图里那条
 *     「UBT 编译通过（497s，target=TestFPSEditor）」的
 *   · complete 带文件产出 → 开发产出
 *   · ToolError:*            → 失败也是一次执行，错误详情同样值得留档（全库 401 条）
 *   · thought_done 带文件产出 → agent 动作的产出清单
 *
 * 不收：纯一行 message 的 thought_done（全库 6045 条）。点进去只有一句话，
 * 等于把面板灌成噪音 —— 和死链一样糟，只是糟在另一头。
 *
 * 再从同一时段的 reject 日志里补充结构化编译输出（command/exit_code/errors/
 * warnings/raw_tail），拼成控制台文本供右侧输出区展示。
 *
 * @param {Array} logs  /tickets/{id}/logs 返回的日志（DESC，需正序处理）
 * @returns {Array} 任务项数组（type:'cli_task'）
 */
function _buildTicketTasksFromLogs(logs) {
    const asc = [...(logs || [])].reverse();   // DB 是 DESC → 转正序
    const parse = (d) => {
        if (!d) return {};
        if (typeof d === 'object') return d;
        try { return JSON.parse(d); } catch { return {}; }
    };
    const filesOf = (d) => (Array.isArray(d.file_paths) && d.file_paths.length ? d.file_paths
                         : Array.isArray(d.git_files) && d.git_files.length ? d.git_files
                         : Array.isArray(d.files) ? d.files : []);

    const tasks = [];
    const pending = {};   // 未配对的 tool_start，按工具名索引

    // 建表的同时记 logId → taskId，供日志条目上的链接查（见 _TICKET_TASK_INDEX）
    const ticketId = (asc.find(l => l.ticket_id) || {}).ticket_id || ticketState.currentTimelineTicketId || '';
    const index = {};
    const push = (log, task) => {
        if (ticketId && !task.ticket_id) task.ticket_id = ticketId;
        tasks.push(task);
        if (log.id) index[log.id] = task.id;
    };

    // 收集 reject 日志（结构化编译详情），按时间用于就近匹配
    const rejects = asc
        .filter(l => l.action === 'reject')
        .map(l => ({ t: new Date(l.created_at || 0).getTime(), d: parse(l.detail) }));

    for (let i = 0; i < asc.length; i++) {
        const log = asc[i];
        const act = log.action || '';
        const d = parse(log.detail);

        // ── ToolError:xxx：一次失败的执行 ──────────────────────────
        // action 形如 ToolError:agent:DevAgent.develop / ToolError:git:push_failed
        if (act.startsWith('ToolError')) {
            const tool = d.tool_name || act.replace(/^ToolError:/, '') || 'tool';
            push(log, {
                id: `titk-${log.id || Math.random().toString(36).slice(2)}`,
                type: 'cli_task',
                title: tool,
                tool,
                status: 'error',
                output: [`✗ ${tool} 执行失败`, '', d.error || '(无错误详情)'].join('\n'),
                cmd: '',
                duration_ms: d.duration_ms || 0,
                created_at: log.created_at,
                ts: log.created_at ? log.created_at.slice(11, 19) : '',
                session_key: 'ticket_tasks',
                session_label: '工单后台任务',
            });
            continue;
        }

        // ── skill_step_done / skill_step_error 带产出或摘要 ──────────
        if (act === 'skill_step_done' || act === 'skill_step_error') {
            if (d.task_id) continue;   // 已指向真命令记录 TCMD-*，由 _TICKET_CMD_REF 接管
            const files = filesOf(d);
            const summary = d.output_summary || d.reason || '';
            const archivedStream = (window._TICKET_STEP_STREAM_ARCHIVE || {})[log.id] || '';
            if (!files.length && !summary && !archivedStream) continue;
            const stepTitle = d.step_name || d.message || '步骤执行';
            const lines = [];
            if (d.message) lines.push(d.message, '');
            if (summary) lines.push(summary, '');
            if (files.length) {
                lines.push(`产出 ${files.length} 个文件：`);
                files.forEach(f => lines.push(`  📄 ${f}`));
            }
            if (archivedStream) {
                lines.push('', '── 思考与执行流记录 ──', archivedStream);
            }
            push(log, {
                id: `titk-${log.id || Math.random().toString(36).slice(2)}`,
                type: 'cli_task',
                title: stepTitle,
                tool: log.agent_type || 'step',
                status: act === 'skill_step_error' ? 'error' : 'success',
                output: lines.join('\n').trim() || '(无详情)',
                cmd: '',
                duration_ms: d.duration_ms || 0,
                created_at: log.created_at,
                ts: log.created_at ? log.created_at.slice(11, 19) : '',
                session_key: 'ticket_tasks',
                session_label: '工单后台任务',
            });
            continue;
        }

        // ── thought_done 带文件产出：agent 动作的产出清单 ───────────
        if (act === 'thought_done') {
            const files = filesOf(d);
            if (!files.length) continue;               // 纯一行 message 的不收（噪音）
            // 紧随其后的 complete 往往把同一批文件再报一遍（36/40 条文件集合完全相同），
            // 建两条重复任务没意义 —— 让信息更全的 complete 去建
            const dup = asc.slice(i + 1, i + 4).some(n =>
                n.action === 'complete' && filesOf(parse(n.detail)).some(f => files.includes(f)));
            if (dup) continue;
            const msg = d.message || '';
            const toolM = msg.match(/完成\s+([a-z_]+)/i);
            const tool = toolM ? toolM[1] : (d.status || 'agent');
            const lines = [`产出 ${files.length} 个文件：`];
            files.forEach(f => lines.push(`  📄 ${f}`));
            if (msg) lines.unshift(msg, '');
            push(log, {
                id: `titk-${log.id || Math.random().toString(36).slice(2)}`,
                type: 'cli_task',
                title: tool,
                tool,
                status: /fail|error/i.test(d.status || '') ? 'error' : 'success',
                output: lines.join('\n'),
                cmd: '',
                duration_ms: d.elapsed_ms || 0,
                created_at: log.created_at,
                ts: log.created_at ? log.created_at.slice(11, 19) : '',
                session_key: 'ticket_tasks',
                session_label: '工单后台任务',
            });
            // 「开始 write_prd」和「完成 write_prd」是同一轮，开始那条也要能点进后台任务
            for (let j = i - 1; j >= 0; j--) {
                const prev = asc[j];
                const pa = prev.action || '';
                if (pa === 'thought_start' && (prev.agent_type || '') === (log.agent_type || '')) {
                    if (prev.id) index[prev.id] = tasks[tasks.length - 1].id;
                    break;
                }
                if (pa === 'thought_done' || pa === 'complete') break;
            }
            continue;
        }

        if (act !== 'tool_start' && act !== 'tool_done' && act !== 'complete') continue;

        // complete：两副面孔 —— UE 的编译/Playtest（带 command/exit_code，**无文件**）
        // 和开发产出（带文件列表）。当年只认后者，于是截图里那条
        // 「UBT 编译通过（497s，target=TestFPSEditor）」一直没有后台记录。
        if (act === 'complete') {
            const files = filesOf(d);
            const hasCmd = d.command !== undefined || d.exit_code !== undefined;
            if (!files.length && !hasCmd) continue;   // 既无产出也无命令 → 不建任务

            const lines = [];
            let title = '开发产出';
            let tool = 'develop';

            if (hasCmd) {
                const cmdStr = Array.isArray(d.command) ? d.command.join(' ') : String(d.command || '');
                // 编译/测试型：标题取 message 的头一段（「UBT 编译通过」「Playtest 通过」）
                const msg0 = d.message || '';
                title = msg0.split(/[（(]/)[0].trim() || '执行完成';
                tool = /playtest/i.test(msg0) || d.screenshots ? 'run_playtest' : 'run_engine_compile';
                if (msg0) lines.push(msg0, '');
                if (cmdStr) lines.push(`$ ${cmdStr}`);
                if (d.exit_code !== undefined) lines.push(`exit_code = ${d.exit_code}`);
                if (d.summary && typeof d.summary === 'object') {
                    const s = d.summary;
                    lines.push(`\n用例：总计 ${s.total ?? '?'} · 通过 ${s.passed ?? 0} · 失败 ${s.failed ?? 0} · 跳过 ${s.skipped ?? 0}`);
                }
                const prods = Array.isArray(d.products) ? d.products : [];
                if (prods.length) {
                    lines.push(`\n── 产物 (${prods.length}) ──`);
                    prods.forEach(p => lines.push(`  ${typeof p === 'string' ? p : JSON.stringify(p)}`));
                }
                const shots = Array.isArray(d.screenshots) ? d.screenshots : [];
                if (shots.length) {
                    lines.push(`\n── 截图 (${shots.length}) ──`);
                    shots.forEach(s => lines.push(`  ${typeof s === 'string' ? s : JSON.stringify(s)}`));
                }
            }
            if (files.length) {
                if (lines.length) lines.push('');
                lines.push(`产出 ${files.length} 个文件：`);
                files.forEach(f => lines.push(`  📄 ${f}`));
            }
            if (d.result_summary) lines.push(`\n备注：${d.result_summary}`);
            if (d.git_commit) lines.push(`\ngit commit: ${d.git_commit}`);

            const completeCmd = Array.isArray(d.command) ? d.command.join(' ') : String(d.command || '');
            push(log, {
                id: `titk-${log.id || Math.random().toString(36).slice(2)}`,
                type: 'cli_task',
                title,
                tool,
                status: (d.exit_code !== undefined && d.exit_code !== 0) ? 'error' : 'success',
                output: lines.join('\n'),
                cmd: completeCmd,
                duration_ms: d.duration_ms || 0,
                created_at: log.created_at,
                ts: log.created_at ? log.created_at.slice(11, 19) : '',
                session_key: 'ticket_tasks',
                session_label: '工单后台任务',
            });
            continue;
        }

        // 工具名：detail 里没有独立字段，从 message 里抠 "开始 xxx" / "完成 xxx (…)"
        const msg = d.message || '';
        const toolMatch = msg.match(/(?:开始|完成)\s+([a-z_]+)/i);
        const tool = toolMatch ? toolMatch[1] : (act === 'tool_start' ? 'tool' : (pending._last || 'tool'));

        if (act === 'tool_start') {
            pending[tool] = { start: log, startMs: new Date(log.created_at || 0).getTime() };
            pending._last = tool;
            continue;
        }

        // tool_done：配对
        const started = pending[tool] || pending[pending._last] || {};
        delete pending[tool];
        const startLog = started.start;
        const doneMs = new Date(log.created_at || 0).getTime();

        // 状态：message 里带 status=xxx；error/compile_failed → error
        const statusMatch = msg.match(/status=([a-z_]+)/i);
        const rawStatus = statusMatch ? statusMatch[1] : '';
        const isErr = /fail|error|compile_failed/i.test(rawStatus) || log.level === 'error';
        const durMatch = msg.match(/\((\d+)\s*ms\)/);
        const durationMs = durMatch ? parseInt(durMatch[1], 10) : (started.startMs ? doneMs - started.startMs : 0);

        // 就近找一条 reject（编译详情），时间落在 [startMs, doneMs+2s] 内
        const near = rejects.find(r => r.t >= (started.startMs || 0) - 1000 && r.t <= doneMs + 2000);

        // 拼控制台输出
        const outParts = [];
        if (d.output_summary) outParts.push(d.output_summary);
        if (near) {
            const rd = near.d;
            const nearCmd = Array.isArray(rd.command) ? rd.command.join(' ') : String(rd.command || '');
            if (nearCmd)       outParts.push(`$ ${nearCmd}`);
            if (rd.exit_code !== undefined) outParts.push(`exit_code = ${rd.exit_code}`);
            const errs = Array.isArray(rd.errors) ? rd.errors : [];
            if (errs.length) {
                outParts.push(`\n── errors (${errs.length}) ──`);
                errs.forEach(e => {
                    const f = (e.file || '?').replace(/\\/g, '/').split('/').pop();
                    outParts.push(`${f}${e.line != null ? ':' + e.line : ''}  ${e.code || ''}  ${e.msg || ''}`.trim());
                });
            }
            const warns = Array.isArray(rd.warnings) ? rd.warnings : [];
            if (warns.length) {
                outParts.push(`\n── warnings (${warns.length}) ──`);
                warns.forEach(w => {
                    const f = (w.file || '?').replace(/\\/g, '/').split('/').pop();
                    outParts.push(`${f}${w.line != null ? ':' + w.line : ''}  ${w.msg || ''}`.trim());
                });
            }
            if (rd.raw_tail) outParts.push(`\n── raw log (tail) ──\n${rd.raw_tail}`);
        }
        const output = outParts.join('\n') || msg || '(无输出)';

        const rawNearCmd = near?.d?.command;
        const nearCmdStr = Array.isArray(rawNearCmd) ? rawNearCmd.join(' ') : String(rawNearCmd || '');
        push(log, {
            id: `titk-${log.id || Math.random().toString(36).slice(2)}`,
            type: 'cli_task',
            title: tool,
            tool,
            status: isErr ? 'error' : 'success',
            output,
            cmd: nearCmdStr,
            duration_ms: durationMs,
            created_at: (startLog || log).created_at,
            ts: (startLog || log).created_at ? (startLog || log).created_at.slice(11, 19) : '',
            session_key: 'ticket_tasks',
            session_label: '工单后台任务',
        });
        // tool_start 只是被配对吸收，自己不建任务；但它在时间轴上也是一条
        // 「开始 xxx」，指向同一次执行 —— 一并记进索引，让它也能点
        if (startLog && startLog.id) index[startLog.id] = tasks[tasks.length - 1].id;
    }

    // ── 尚未收到 done 的进行中步骤/阶段：合成为 running 任务项，保证点击「📟 后台任务」能选中并看到实时状态 ──
    let lastStartIdx = -1;
    for (let k = asc.length - 1; k >= 0; k--) {
        const a = asc[k].action || '';
        if (a === 'thought_start' || a === 'tool_start') {
            lastStartIdx = k;
            break;
        }
    }
    if (lastStartIdx >= 0) {
        const tail = asc.slice(lastStartIdx);
        const tailFinished = tail.some(l =>
            ['thought_done', 'tool_done', 'complete', 'reject', 'blocked', 'cancelled'].includes(l.action || '')
        ) || !!(window._TICKET_STOPPED && ticketId && window._TICKET_STOPPED[ticketId]);
        if (!tailFinished) {
            const doneSteps = new Set();
            tail.forEach(l => {
                if (l.action === 'skill_step_done' || l.action === 'skill_step_error') {
                    const sd = parse(l.detail);
                    doneSteps.add(`${l.agent_type || ''}:${sd.step_index || 0}:${sd.step_name || ''}`);
                }
            });
            // 从尾段找正在跑的 skill_step_start，没有则取 thought_start / tool_start 本身
            let activeLog = tail[0];
            for (const l of tail) {
                if (l.action === 'skill_step_start') {
                    const sd = parse(l.detail);
                    const key = `${l.agent_type || ''}:${sd.step_index || 0}:${sd.step_name || ''}`;
                    if (!doneSteps.has(key)) activeLog = l;
                }
            }
            const ad = parse(activeLog.detail);
            const activeTitle = ad.step_name || ad.message || `${activeLog.agent_type || 'Agent'} 执行中`;
            window._TICKET_LIVE_STREAM_BUF = window._TICKET_LIVE_STREAM_BUF || {};
            const backendStream = activeLog._live_stream || tail[0]?._live_stream || '';
            if (backendStream && backendStream.length > (window._TICKET_LIVE_STREAM_BUF[ticketId] || '').length) {
                window._TICKET_LIVE_STREAM_BUF[ticketId] = backendStream;
            }
            const streamEl = document.getElementById(`ticket-stream-${ticketId}`)?.querySelector('.stream-text')
                          || document.getElementById(`feed-stream-${ticketId}`)?.querySelector('.feed-stream-text');
            const liveStream = (window._TICKET_LIVE_STREAM_BUF[ticketId] || streamEl?.textContent || '').trim();
            const waiting = _liveStreamIsWaiting(liveStream);
            const runLines = [
                `🔄 正在执行：${activeTitle}`,
                `Agent: ${activeLog.agent_type || 'System'}`,
                `开始时间: ${activeLog.created_at || ''}`,
                '',
                waiting
                    ? _waitingForModelHint(activeLog.created_at)
                    : `── 实时思考流（持续累加） ──\n${liveStream}`,
            ];
            const runTask = {
                id: `titk-${activeLog.id || 'running'}`,
                type: 'cli_task',
                title: activeTitle,
                tool: activeLog.agent_type || 'running',
                status: 'running',
                output: runLines.join('\n'),
                cmd: '',
                duration_ms: 0,
                created_at: activeLog.created_at,
                ts: activeLog.created_at ? activeLog.created_at.slice(11, 19) : '',
                session_key: 'ticket_tasks',
                session_label: '工单后台任务',
                ticket_id: ticketId,
                project_id: projectState.currentProjectId || '',
                _lastLiveAt: (_CLI_TASKS_MEM[`titk-${activeLog.id || 'running'}`] || {})._lastLiveAt
                    || Date.parse(activeLog.created_at || '')
                    || Date.now(),
            };
            tasks.push(runTask);
            if (activeLog.id) index[activeLog.id] = runTask.id;
            tail.forEach(l => {
                const a = l.action || '';
                if (l.id && (a === 'thought_start' || a === 'tool_start'
                    || a === 'skill_step_start' || a === 'llm_call')) {
                    index[l.id] = runTask.id;
                }
            });
        }
    }

    if (ticketId) _TICKET_TASK_INDEX[ticketId] = index;
    return tasks;
}

/**
 * 同一轮里重复调用 _refreshTasksPanel 时复用同一个在途请求。
 *
 * 为什么需要：挂载面板（_mountTasksPane / _openTasksInSidePanel）自己会刷一次，
 * 但它们不是 async，刷新是 fire-and-forget；而 openTaskFromLog 必须**等**刷新
 * 结束才能从 _CLI_TASKS_MEM 里找任务。于是 _openTicketTasksPanel 补了一次 await ——
 * 不去重的话同一个工单日志会连拉两遍。
 *
 * 但**不能只是简单复用**：过滤条件（_tasksTicketFilter / 状态 tab）是模块级可变状态，
 * 若 _setTasksFilter 在请求在途时切了 tab，直接把旧 Promise 让出去，新过滤就永远不生效了。
 * 所以在途期间再次请求会置 _tasksRefreshAgain，等当前这轮结束后**补跑一次**，
 * 拿到的是切换后的条件。
 */
let _tasksRefreshInFlight = null;
let _tasksRefreshAgain = false;
async function _refreshTasksPanel() {
    if (_tasksRefreshInFlight) {
        _tasksRefreshAgain = true;
        return _tasksRefreshInFlight;
    }
    _tasksRefreshInFlight = (async () => {
        try {
            await _refreshTasksPanelInner();
            // 期间有人改了过滤条件 → 用新条件再跑一轮（只补一次，不滚雪球）
            while (_tasksRefreshAgain) {
                _tasksRefreshAgain = false;
                await _refreshTasksPanelInner();
            }
        } finally {
            _tasksRefreshInFlight = null;
            _tasksRefreshAgain = false;
        }
    })();
    return _tasksRefreshInFlight;
}

async function _refreshTasksPanelInner() {
    const controls = createRenderActions();
    const listEl = document.getElementById('tasksPanelList');
    if (!listEl) return;
    listEl.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text-muted);">加载中…</div>';
    for (const k in _TASKS_BY_ID) delete _TASKS_BY_ID[k];
    _TASKS_PANEL_GROUPS = {};

    try {
        // ── 工单过滤模式：只显示当前工单的后台任务（从工单日志合成）──────────
        if (chatState.tasksTicketFilter) {
            let ticketBuilt = [];
            try {
                const data = await api(`/tickets/${chatState.tasksTicketFilter}/logs`);
                ticketBuilt = _buildTicketTasksFromLogs(data.logs || []);
            } catch (e) {
                listEl.innerHTML = `<div style="padding:20px;color:var(--danger);">加载工单任务失败: ${escapeHtml(String(e))}</div>`;
                return;
            }
            // 真命令记录（ticket_command_log）。合成任务保留是因为 40035 条历史日志
            // 没有真记录，删了旧工单链接全灭；但同一次执行两边都有时，以真的为准 ——
            // 按 log_id 把被覆盖的合成项丢掉，避免一次执行显示成两行。
            let realTasks = [];
            try {
                const cd = await api(`/tickets/${chatState.tasksTicketFilter}/command-logs`);
                realTasks = (cd.records || []).map(_recordToTask);
                const coveredLogIds = new Set((cd.records || []).map(r => r.log_id).filter(Boolean));
                if (coveredLogIds.size) {
                    const idx = _TICKET_TASK_INDEX[chatState.tasksTicketFilter] || {};
                    const dropIds = new Set();
                    coveredLogIds.forEach(lid => { if (idx[lid]) dropIds.add(idx[lid]); });
                    ticketBuilt = ticketBuilt.filter(t => !dropIds.has(t.id));
                }
            } catch (e) { console.warn('命令记录加载失败', e); }

            ticketBuilt = ticketBuilt.concat(realTasks)
                .sort((a, b) => String(a.created_at || '').localeCompare(String(b.created_at || '')));
            // 同步到内存表，供 _selectTaskItem / _renderCliTaskOutput 读取。
            // 刷新不能盖掉更长的实时思考流，否则后台看起来像冻在打开那一瞬间。
            ticketBuilt.forEach(t => {
                const prev = _CLI_TASKS_MEM[t.id];
                if (prev && (prev.output || '').length > (t.output || '').length) {
                    t.output = prev.output;
                }
                if (prev) {
                    t._baseHeader = prev._baseHeader || t._baseHeader;
                    t._lastLiveAt = prev._lastLiveAt || t._lastLiveAt;
                }
                _CLI_TASKS_MEM[t.id] = t;
            });
            // 若当前还没选中本工单的任务（或选中的是上一次看过的旧任务），优先自动选中 running 或最新一条
            if (!ticketBuilt.some(t => t.id === chatState.cliActiveTaskId) && ticketBuilt.length) {
                const runningOne = ticketBuilt.filter(t => t.status === 'running').pop();
                const pick = runningOne || ticketBuilt[ticketBuilt.length - 1];
                chatState.cliActiveTaskId = pick.id;
                const outEl = document.getElementById('tasksPanelOutput');
                if (outEl) _renderCliTaskOutput(pick.id, outEl);
            }

            // 应用状态过滤 tab
            _updateTasksFilterCounts(ticketBuilt);
            const af = document.querySelector('.tasks-tab.active')?.dataset?.filter || 'all';
            const filtered = ticketBuilt.filter(t => _taskMatchesFilter(t, af));

            const shortId = chatState.tasksTicketFilter.slice(-6);
            if (!filtered.length) {
                listEl.innerHTML = `<div class="tasks-day-sep">工单 #${escapeHtml(shortId)}</div>`
                    + '<div style="padding:20px;text-align:center;color:var(--text-muted);">该工单暂无后台任务</div>';
                return;
            }
            controls.mount(listEl, `<div class="tasks-day-sep">工单 #${escapeHtml(shortId)} · ${filtered.length} 个任务</div>`
                + filtered.map((t, i) => {
                    const isActive = t.id === chatState.cliActiveTaskId;
                    const sIcon = { running:'🔄', success:'✅', error:'❌', failed:'❌', cancelled:'⏹' }[t.status] || '•';
                    const durText = t.duration_ms ? `${t.duration_ms}ms` : '';
                    const rawCmd = t.cmd || '';
                    const cmd = Array.isArray(rawCmd) ? rawCmd.join(' ') : String(rawCmd);
                    const cmdShort = cmd.length > 50 ? '…' + cmd.slice(-48) : cmd;
                    const cmdHtml = cmd ? `<div class="tpi-cmd" title="${escapeHtml(cmd)}">$ ${escapeHtml(cmdShort)}</div>` : '';
                    _TASKS_BY_ID[t.id] = t;
                    const stopBtn = _taskCanStop(t)
                        ? `<button type="button" class="tpi-stop" title="停止" ${controls.click((event, node) => { event.stopPropagation(); _stopBackgroundTask(node); })}>⏹</button>`
                        : '';
                    return `
                    <div class="tasks-panel-item${isActive ? ' active' : ''}" ${_taskRowDataAttrs(t)}
                         ${controls.click((_event, node) => _selectTaskItem(_taskFromRow(node)))}>
                        <div class="tpi-main">
                            <span class="tpi-seq">#${i + 1}</span>
                            <span class="tpi-icon">${sIcon}</span>
                            <span class="tpi-title">${escapeHtml(t.title || '')}</span>
                            ${stopBtn}
                        </div>
                        <div class="tpi-meta">
                            ${durText ? `<span class="tpi-dur">${escapeHtml(durText)}</span>` : ''}
                            ${t.ts ? `<span class="tpi-time">${escapeHtml(t.ts)}</span>` : ''}
                        </div>
                        ${cmdHtml}
                    </div>`;
                }).join(''));
            return;
        }

        // 从 API 拉 cli-tasks 历史（含 DB 持久化记录），不按 session_id 过滤
        // session_key 现在是消息级 msg_group_key，与 chat_session_id 不同
        const cliUrl = projectState.currentProjectId
            ? `/projects/${projectState.currentProjectId}/chat/cli-tasks`
            : `/chat/cli-tasks`;
        let cliTasksFromApi = [];
        try {
            const cliResp = await api(cliUrl);
            cliTasksFromApi = (cliResp?.tasks || []).map(t => ({...t, type: 'cli_task'}));
            // 同步到内存（避免和 SSE 实时更新冲突：内存中 running 的优先）
            for (const t of cliTasksFromApi) {
                const outputText = Array.isArray(t.output_lines) ? t.output_lines.join('\n') : (t.output || '');
                if (!_CLI_TASKS_MEM[t.id]) {
                    // output_lines → output 字符串，方便 _renderCliTaskOutput 统一读取
                    _CLI_TASKS_MEM[t.id] = { ...t, output: outputText };
                } else {
                    if (outputText.length >= (_CLI_TASKS_MEM[t.id].output || '').length) {
                        _CLI_TASKS_MEM[t.id].output = outputText;
                    }
                    if (_CLI_TASKS_MEM[t.id].status === 'running' && t.status && t.status !== 'running') {
                        _CLI_TASKS_MEM[t.id].status = t.status;
                    }
                }
            }
        } catch(_) {}

        const url = projectState.currentProjectId ? `/projects/${projectState.currentProjectId}/commands/tasks` : `/commands/tasks`;
        const resp = await originalApi(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
        const ticketTasks = resp?.data?.tasks || [];
        _runningTicketTasksCount = ticketTasks.filter(
            t => t && _taskStatusIsLive(t.status)
        ).length;
        _updateRunningTasksPill();

        // 合并内存 CLI 任务（按时间正序，#1 = 最早执行）
        const cliTasks = Object.values(_CLI_TASKS_MEM).sort((a,b) => (a.created_at||a.ts||'').localeCompare(b.created_at||b.ts||''));
        const allUnfiltered = [...cliTasks, ...ticketTasks];
        _updateTasksFilterCounts(allUnfiltered);

        const activeFilter = document.querySelector('.tasks-tab.active')?.dataset?.filter || 'all';
        const allTasks = allUnfiltered.filter(t => _taskMatchesFilter(t, activeFilter));

        const statusIcon = s => ({
            running: '🔄', in_progress: '🔄', executing: '🔄', pending: '⏳', queued: '⏳',
            success: '✅', error: '❌', failed: '❌', cancelled: '⏹',
        }[s] || '•');

        if (!allTasks.length) {
            listEl.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text-muted);">✅ 无任务记录</div>';
            return;
        }

        // 按来源分组：工单/CI 用 project:{id}，绝不粘到当前对话下面。
        // CLI 仍用 session_key；没有 key 的才按 120 秒间隔切。
        const SESSION_GAP_MS = 120 * 1000;
        const sessionGroups = [];
        let curGroup = null;
        let grpCounter = 0;
        for (const t of allTasks) {
            const tMs = t.created_at ? new Date(t.created_at).getTime() : 0;
            const gk = _taskGroupKey(t);

            let needNewGroup = false;
            if (!curGroup) {
                needNewGroup = true;
            } else if (gk && gk !== curGroup.key) {
                needNewGroup = true;
            } else if (!gk && curGroup._lastMs && tMs && (tMs - curGroup._lastMs) > SESSION_GAP_MS) {
                needNewGroup = true;
            }

            if (needNewGroup) {
                grpCounter++;
                const tsStr = t.created_at ? String(t.created_at).slice(0, 16).replace('T', ' ') : '';
                const label = _taskGroupLabel(t) || (tsStr ? `对话 · ${tsStr}` : `对话 ${grpCounter}`);
                curGroup = {
                    key: gk || `auto_${grpCounter}`,
                    label,
                    items: [],
                    _lastMs: tMs,
                    _firstMs: tMs,
                    project_id: (t.type === 'ticket' || t.type === 'ci_build') ? (t.project_id || '') : '',
                };
                sessionGroups.push(curGroup);
            }
            curGroup.items.push({ t, idx: curGroup.items.length + 1 });
            if (tMs) curGroup._lastMs = tMs;
            _TASKS_BY_ID[t.id] = t;
        }

        // 按组内最后一条任务时间倒序（最新会话在顶部）
        sessionGroups.sort((a, b) => (b._lastMs || 0) - (a._lastMs || 0));

        // 计算日期标签（今天 / 昨天 / N天前）
        const _dayLabel = (ms) => {
            if (!ms) return '';
            const now = new Date(); const d = new Date(ms);
            const diffDays = Math.floor((now.setHours(0,0,0,0) - d.setHours(0,0,0,0)) / 86400000);
            if (diffDays === 0) return '今天';
            if (diffDays === 1) return '昨天';
            return `${diffDays} 天前`;
        };
        // 在 groups 间插入日期分隔符
        let lastDayLabel = null;

        // 读取折叠状态（key → collapsed bool），默认只展开最新一组
        const _grpCollapsed = {};
        sessionGroups.forEach((grp, i) => {
            const stored = sessionStorage.getItem(`tasks_grp_${grp.key}`);
            _grpCollapsed[grp.key] = stored !== null ? stored === '1' : i > 0;
        });

        controls.mount(listEl, sessionGroups.map((grp, gi) => {
            const collapsed = _grpCollapsed[grp.key];
            const grpId = `tasks_grp_body_${gi}`;
            const headerTs = grp._lastMs
                ? (() => { try { return new Date(grp._lastMs).toLocaleTimeString('zh-CN',{hour12:false}); } catch { return ''; } })()
                : '';

            // 日期分隔符
            const dayLabel = _dayLabel(grp._lastMs);
            let daySepHtml = '';
            if (dayLabel !== lastDayLabel) {
                lastDayLabel = dayLabel;
                daySepHtml = dayLabel
                    ? `<div class="tasks-day-sep">${dayLabel}</div>`
                    : '';
            }

            const headerLabel = escapeHtml(grp.label) + (headerTs ? ` <span style="opacity:.4;font-weight:400;">${escapeHtml(headerTs)}</span>` : '');
            const arrow = collapsed ? '▶' : '▼';

            _TASKS_PANEL_GROUPS[grp.key] = {
                key: grp.key,
                label: grp.label,
                project_id: grp.project_id || '',
                items: grp.items.map(({ t }) => t),
            };

            // 统计当前组状态
            const runCount  = grp.items.filter(({t}) => _taskStatusIsLive(t.status)).length;
            const errCount  = grp.items.filter(({t}) => t.status === 'error' || t.status === 'failed').length;
            const badgeHtml = runCount ? `<span class="tasks-grp-badge running">${runCount}</span>`
                            : errCount ? `<span class="tasks-grp-badge error">${errCount}</span>` : '';
            const canOpenSource = !!(grp.project_id);
            const canStopGrp = grp.items.some(({ t }) => _taskCanStop(t));
            const srcBtn = canOpenSource
                ? `<button type="button" class="tasks-grp-source" title="进入来源项目" ${controls.click(event => { event.stopPropagation(); _openTaskGroupSource(grp.key); })}>来源</button>`
                : '';
            const stopGrpBtn = canStopGrp
                ? `<button type="button" class="tasks-grp-stop" title="停止本组可停任务" ${controls.click(event => { event.stopPropagation(); _stopTaskGroup(grp.key); })}>⏹</button>`
                : '';

            const header = `<div class="tasks-grp-header" data-grp-key="${escapeHtml(grp.key)}" data-grp-id="${grpId}"
                ${controls.click((_event, node) => _toggleTaskGroup(node))}>
                <span class="tasks-grp-arrow">${arrow}</span>
                <span class="tasks-grp-label">${headerLabel}</span>
                ${badgeHtml}
                ${srcBtn}
                ${stopGrpBtn}
                <span class="tasks-grp-count">${grp.items.length} 步</span>
            </div>`;

            const items = grp.items.map(({ t, idx }) => {
                const isCli    = t.type === 'cli_task';
                const isActive = t.id === chatState.cliActiveTaskId;
                const durText  = isCli && t.duration_ms ? `${t.duration_ms}ms` : (t.elapsed || '');
                const tsRaw    = t.created_at
                    ? (() => { try { return new Date(t.created_at).toLocaleTimeString('zh-CN', {hour12:false}); } catch { return t.created_at.slice(11,19); } })()
                    : (t.ts || '');

                // 状态图标
                const sIcon = {running:'🔄',in_progress:'🔄',executing:'🔄',success:'✅',error:'❌',failed:'❌',pending:'⏳',queued:'⏳',todo:'⏳',cancelled:'⏹'}[t.status] || '•';

                // 工具名（从 title 提取更简洁的显示名）
                const rawTitle = t.title || '';
                const displayTitle = rawTitle.length > 40 ? rawTitle.slice(0, 38) + '…' : rawTitle;

                // cmd 行（只取最后一段，避免过长路径）
                const rawCmd = t.cmd || '';
                const cmd = Array.isArray(rawCmd) ? rawCmd.join(' ') : String(rawCmd);
                const cmdShort = cmd.length > 50 ? '…' + cmd.slice(-48) : cmd;
                const cmdHtml  = isCli && cmd
                    ? `<div class="tpi-cmd" title="${escapeHtml(cmd)}">$ ${escapeHtml(cmdShort)}</div>`
                    : '';
                const srcLabel = (t.type === 'ticket' || t.type === 'ci_build') ? _taskSourceLabel(t) : '';
                const srcChip = srcLabel
                    ? `<span class="tpi-source" title="打开来源" ${controls.click((event, node) => { event.stopPropagation(); _openTaskSource(node); })}>${escapeHtml(srcLabel)}</span>`
                    : '';
                const stopBtn = _taskCanStop(t)
                    ? `<button type="button" class="tpi-stop" title="停止" ${controls.click((event, node) => { event.stopPropagation(); _stopBackgroundTask(node); })}>⏹</button>`
                    : '';

                return `
                <div class="tasks-panel-item${isActive ? ' active' : ''}" ${_taskRowDataAttrs(t)}
                     ${controls.click((_event, node) => _selectTaskItem(_taskFromRow(node)))}>
                    <div class="tpi-main">
                        <span class="tpi-seq">#${idx}</span>
                        <span class="tpi-icon">${sIcon}</span>
                        <span class="tpi-title">${escapeHtml(displayTitle)}</span>
                        ${stopBtn}
                    </div>
                    <div class="tpi-meta">
                        ${srcChip}
                        ${durText ? `<span class="tpi-dur">${escapeHtml(durText)}</span>` : ''}
                        ${tsRaw ? `<span class="tpi-time">${escapeHtml(tsRaw)}</span>` : ''}
                    </div>
                    ${cmdHtml}
                </div>`;
            }).join('');
            return daySepHtml + header + `<div id="${grpId}" style="${collapsed ? 'display:none;' : ''}">${items}</div>`;
        }).join(''));

        listEl.querySelectorAll('.tasks-panel-item').forEach(el => {
            const isActive = el.dataset.taskId === chatState.cliActiveTaskId;
            el.addEventListener('mouseenter', () => {
                if (el.dataset.taskId !== chatState.cliActiveTaskId)
                    el.style.background = 'var(--bg-hover)';
            });
            el.addEventListener('mouseleave', () => {
                if (el.dataset.taskId !== chatState.cliActiveTaskId) el.style.background = '';
            });
        });

        const outputEl = document.getElementById('tasksPanelOutput');
        if (outputEl) {
            const runningCli = cliTasks.filter(t => t.status === 'running');
            if (!chatState.cliActiveTaskId && runningCli.length > 0) {
                chatState.cliActiveTaskId = runningCli[runningCli.length - 1].id;
            }
            if (chatState.cliActiveTaskId && _CLI_TASKS_MEM[chatState.cliActiveTaskId]) {
                _renderCliTaskOutput(chatState.cliActiveTaskId, outputEl);
                listEl.querySelectorAll('.tasks-panel-item').forEach(el => {
                    el.classList.toggle('active', el.dataset.taskId === chatState.cliActiveTaskId);
                });
            }
        }
    } catch(e) {
        listEl.innerHTML = `<div style="padding:20px;color:var(--danger);">加载失败: ${escapeHtml(String(e))}</div>`;
    }
}

async function _openLocalImageFile(filePath) {
    if (!filePath) return;
    // 本地路径：用 /api/system/open_path 在 Explorer 中选中文件
    // 远端 URL：复制到剪贴板
    if (/^[a-zA-Z]:[\\\/]/.test(filePath) || filePath.startsWith('/')) {
        return openPathInExplorer(filePath, true);
    } else {
        try {
            await navigator.clipboard.writeText(filePath);
            showToast('URL 已复制', 'success');
        } catch {
            showToast('无法复制 URL', 'error');
        }
    }
}

/** 切换状态过滤 tab */
function _setTasksFilter(filter) {
    document.querySelectorAll('.tasks-tab').forEach(btn => {
        btn.classList.toggle('active', btn.dataset.filter === filter);
    });
    _refreshTasksPanel();
}

/** 清除已完成超过 5 分钟的任务 */
function _clearOldCliTasks() {
    const cutoff = Date.now() - 5 * 60 * 1000;
    let removed = 0;
    for (const id in _CLI_TASKS_MEM) {
        const t = _CLI_TASKS_MEM[id];
        if (t.status !== 'running' && t.status !== 'in_progress') {
            const ts = t.created_at ? new Date(t.created_at).getTime() : 0;
            if (!ts || ts < cutoff) { delete _CLI_TASKS_MEM[id]; removed++; }
        }
    }
    if (removed) { showToast(`已清除 ${removed} 条历史任务`, 'success'); _refreshTasksPanel(); }
    else { showToast('没有可清除的历史任务', 'info'); }
}

/** 后台任务列表搜索过滤 */
function _tasksSearch(query) {
    const q = query.trim().toLowerCase();
    document.querySelectorAll('.tasks-panel-item').forEach(el => {
        const text = (el.textContent || '').toLowerCase();
        el.style.display = (!q || text.includes(q)) ? '' : 'none';
    });
    // 隐藏内部全部条目后，同时折叠/展开分组
    document.querySelectorAll('.tasks-grp-header').forEach(header => {
        const bodyId = header.dataset.grpId;
        const body = document.getElementById(bodyId);
        if (!body) return;
        if (q) {
            body.style.display = '';  // 搜索时全展开
            const anyVisible = [...body.querySelectorAll('.tasks-panel-item')].some(el => el.style.display !== 'none');
            header.style.display = anyVisible ? '' : 'none';
        } else {
            header.style.display = '';
        }
    });
}

/** 左右分栏拖拽调宽 */
function _tasksPanelResizeStart(e) {
    e.preventDefault();
    const listEl    = document.getElementById('tasksPanelList');
    const resizerEl = document.getElementById('tasksPanelResizer');
    if (!listEl) return;

    const startX   = e.clientX;
    const startW   = listEl.offsetWidth;
    resizerEl.style.background = 'var(--primary)';

    const onMove = (ev) => {
        const newW = Math.max(120, Math.min(360, startW + ev.clientX - startX));
        listEl.style.width = newW + 'px';
    };
    const onUp = () => {
        resizerEl.style.background = '';
        document.removeEventListener('mousemove', onMove);
        document.removeEventListener('mouseup', onUp);
        // 持久化宽度
        try { localStorage.setItem('tasksPanelListW', listEl.offsetWidth); } catch {}
    };
    document.addEventListener('mousemove', onMove);
    document.addEventListener('mouseup', onUp);
}

/** 恢复上次面板宽度 */
function _restoreTasksPanelWidth() {
    const w = parseInt(localStorage.getItem('tasksPanelListW') || '200', 10);
    const listEl = document.getElementById('tasksPanelList');
    if (listEl && w >= 120 && w <= 360) listEl.style.width = w + 'px';
}

function _toggleTaskGroup(headerEl) {
    const grpKey = headerEl.dataset.grpKey;
    const bodyId  = headerEl.dataset.grpId;
    const body = document.getElementById(bodyId);
    if (!body) return;
    const collapsed = body.style.display === 'none';
    body.style.display = collapsed ? '' : 'none';
    const arrow = headerEl.querySelector('span:first-child');
    if (arrow) arrow.textContent = collapsed ? '▼' : '▶';
    // 持久化折叠状态
    sessionStorage.setItem(`tasks_grp_${grpKey}`, collapsed ? '0' : '1');
}

async function _selectTaskItem(task) {
    const outputEl = document.getElementById('tasksPanelOutput');
    if (!outputEl) return;
    if (!task || !task.id) {
        outputEl.textContent = '选择任务查看输出';
        return;
    }
    _TASKS_BY_ID[task.id] = { ...(_TASKS_BY_ID[task.id] || {}), ...task };

    // 更新选中高亮
    chatState.cliActiveTaskId = task.id;
    document.querySelectorAll('.tasks-panel-item').forEach(el => {
        const active = el.dataset.taskId === task.id;
        el.style.background = active ? 'var(--bg-elevated)' : '';
        el.style.borderLeft = active ? '2px solid var(--primary)' : '';
    });

    outputEl.textContent = '加载中…';

    try {
        if (task.type === 'ticket' && task.project_id) {
            // 读取工单最近日志
            const data = await api(`/tickets/${task.id}/logs?limit=200`);
            const logs = data.logs || [];
            if (!logs.length) {
                _renderTaskOutput(outputEl, {
                    taskId: task.id, status: task.status,
                    statusLabel: `工单 ${task.status || ''} · 尚未执行`,
                    text: '这张工单还在排队，没有跑过 Agent，所以没有控制台输出。\n点「停止」取消排队，或点「来源」打开项目看板。',
                    foldJson: false,
                    maxLines: 20,
                    task: task,
                });
                return;
            }
            const text = logs.map(l => {
                const ts = l.created_at ? l.created_at.slice(11,19) : '';
                const detail = typeof l.detail === 'string' ? l.detail
                    : (l.detail?.message || JSON.stringify(l.detail || ''));
                return `[${ts}] [${l.agent_type||'?'}] ${l.action||''}: ${detail}`;
            }).join('\n');
            _renderTaskOutput(outputEl, {
                taskId: task.id, status: task.status,
                statusLabel: `工单 ${task.status || ''} · ${logs.length} 条日志`,
                durationText: task.elapsed && task.elapsed !== '?' ? task.elapsed : '',
                text,
                // 每行开头都是 [时间] 前缀，整段不是 JSON，别去折
                foldJson: false,
                // 接口已经 limit=200，再截到 25 行等于白拉一趟
                maxLines: 200,
                task: task,
            });
        } else if (task.type === 'ci_build') {
            // 显示 CI 构建日志尾部。title 已经是 'CI: package_client'，别再套一层「CI 构建」
            _renderTaskOutput(outputEl, {
                taskId: task.id, status: task.status,
                statusLabel: task.title || 'CI 构建',
                durationText: task.elapsed && task.elapsed !== '?' ? task.elapsed : '',
                text: task.log_tail || '（无输出）',
                task: task,
            });
        } else if (task.type === 'cli_task') {
            // CLI 工具任务：优先用内存，兜底拉 API
            chatState.cliActiveTaskId = task.id;
            if (_CLI_TASKS_MEM[task.id]) {
                _renderCliTaskOutput(task.id, outputEl);
            } else if (String(task.id).startsWith('TCMD-')) {
                // 工单命令记录走自己的表。刷新页面后内存表是空的，这条分支保证
                // 从时间轴点进来仍能拉到全量输出（cli-tasks 那个接口查不到它）
                const d = await api(`/ticket-command-logs/${task.id}`);
                _CLI_TASKS_MEM[task.id] = _recordToTask(d);
                _renderCliTaskOutput(task.id, outputEl);
            } else {
                const apiBase = projectState.currentProjectId ? `/api/projects/${projectState.currentProjectId}/chat` : `/api/chat`;
                const d = await requestRaw(`${apiBase}/cli-tasks/${task.id}`).then(r => r.json());
                // 把 API 返回的任务同步到内存，使后续 _renderCliTaskOutput 可以直接用
                const outputText = (d.output_lines || []).join('\n') || d.output || '';
                _CLI_TASKS_MEM[task.id] = {
                    ...d, type: 'cli_task',
                    output: outputText,
                    cmd: d.cmd || '',
                };
                _renderCliTaskOutput(task.id, outputEl);
            }
        } else {
            // 认不出的任务类型：把原始字段摊平给人看。整段是 JSON，
            // 交给 JSON 折叠就只剩一行 summary，所以 foldJson=false 走普通行
            _renderTaskOutput(outputEl, {
                taskId: task.id || '', status: task.status,
                statusLabel: `${task.type || '未知类型'} · 原始数据`,
                text: JSON.stringify(task, null, 2),
                maxLines: 200, foldJson: false,
            });
        }
        outputEl.scrollTop = outputEl.scrollHeight;
    } catch(e) {
        outputEl.textContent = `加载日志失败: ${e}`;
    }
}

/** 全屏查看工具输出 Modal */
function showToolOutputModal(resultRaw, toolName) {
    const controls = createRenderActions();
    let existing = document.getElementById('toolOutputModal');
    if (existing) existing.remove();

    const label = toolName || 'Bash';
    let content = '';
    if (typeof resultRaw === 'string') {
        try {
            const d = JSON.parse(resultRaw);
            const out = (d.stdout || d.output || '').trim();
            const err = (d.stderr || '').trim();
            const code = d.exit_code !== undefined ? `exit ${d.exit_code}\n\n` : '';
            content = code + (out || '') + (err ? '\n\n[stderr]\n' + err : '');
        } catch { content = resultRaw; }
    } else {
        content = JSON.stringify(resultRaw, null, 2);
    }

    const modal = document.createElement('div');
    modal.id = 'toolOutputModal';
    modal.style.cssText = 'position:fixed;inset:0;z-index:9999;background:rgba(0,0,0,.7);display:flex;align-items:center;justify-content:center;';
    controls.mount(modal, `
        <div style="background:var(--bg-secondary, var(--ads-c-1e1e2e));border:1px solid var(--border);border-radius:10px;
                    width:90vw;max-width:1000px;height:85vh;display:flex;flex-direction:column;overflow:hidden;">
            <div style="display:flex;align-items:center;justify-content:space-between;padding:12px 16px;
                        border-bottom:1px solid var(--border);flex-shrink:0;">
                <span style="font-size:13px;font-weight:600;color:var(--text);">🖥 ${escapeHtml(label)} 输出</span>
                <button class="btn-icon" ${controls.click(() => modal.remove())} style="font-size:16px;">&times;</button>
            </div>
            <pre style="flex:1;overflow:auto;margin:0;padding:14px 16px;font-family:monospace;font-size:12px;
                        line-height:1.6;color:var(--text);white-space:pre-wrap;word-break:break-all;">${escapeHtml(content)}</pre>
            <div style="padding:8px 16px;border-top:1px solid var(--border);display:flex;gap:8px;flex-shrink:0;">
                <button class="btn btn-sm" ${controls.click(() => navigator.clipboard.writeText(content).then(() => showToast('已复制','success'), () => showToast('无法访问剪贴板','warning')))}>📋 复制</button>
                <button class="btn btn-sm" ${controls.click(() => modal.remove())}>关闭</button>
            </div>
        </div>`);
    modal.addEventListener('click', e => { if (e.target === modal) modal.remove(); });
    document.body.appendChild(modal);
}

function _formatToolResult(controls, toolName, resultRaw) {
    if (!resultRaw) return '<span style="opacity:.5">（无返回内容）</span>';

    // Bash/Shell 工具：直接展示原始文本（不做 JSON 解析）
    const _isShell = ['Bash', 'bash', 'shell', 'Shell', 'mcp__ide__executeCode'].includes(toolName);
    if (_isShell) {
        const _txt = typeof resultRaw === 'string' ? resultRaw : JSON.stringify(resultRaw);
        return `<pre class="ctr-code ctr-shell-out" style="max-height:300px;overflow-y:auto;white-space:pre-wrap;word-break:break-all;">${escHtml(_txt.slice(0, 5000))}${_txt.length > 5000 ? '\n… (输出过长，已截断)' : ''}</pre>`;
    }

    let data;
    try { data = JSON.parse(resultRaw); } catch { return `<pre class="ctr-code" style="max-height:300px;overflow-y:auto;">${escHtml(resultRaw.slice(0, 3000))}</pre>`; }

    // web_search_result
    if (data?.type === 'web_search_result') {
        const results = data.results || [];
        if (!results.length) return `<span style="opacity:.5">未找到结果（查询：${escHtml(data.query || '')}）</span>`;
        return results.map(r => `
            <div class="ctr-item">
                <div class="ctr-title"><a href="${escHtml(r.url || '#')}" target="_blank">${escHtml(r.title || r.url || '(无标题)')}</a></div>
                ${r.snippet ? `<div class="ctr-snippet">${escHtml(r.snippet)}</div>` : ''}
                <div class="ctr-url">${escHtml(r.url || '')}</div>
            </div>`).join('');
    }

    // read_files / read_local_file
    if (data?.files || data?.content) {
        const files = data.files || { '文件': data.content };
        return Object.entries(files).map(([path, content]) => {
            const lines = String(content).split('\n');
            const preview = lines.slice(0, 30).join('\n');
            const more = lines.length > 30 ? `\n… 共 ${lines.length} 行` : '';
            return `<div class="ctr-file-name">${escHtml(path)}</div><pre class="ctr-code">${escHtml(preview + more)}</pre>`;
        }).join('');
    }

    // grep
    if (Array.isArray(data) && data[0]?.path && data[0]?.line !== undefined) {
        return data.slice(0, 30).map(m =>
            `<div class="ctr-match"><span class="ctr-match-loc">${escHtml(m.path)}:${m.line}</span>  ${escHtml(m.text || '')}</div>`
        ).join('') + (data.length > 30 ? `<div style="opacity:.5">… 共 ${data.length} 条</div>` : '');
    }

    // shell
    if (data?.exit_code !== undefined) {
        const out = (data.stdout || data.output || '').trim();
        const err = (data.stderr || '').trim();
        return `<div class="ctr-exit">exit ${data.exit_code}</div>` +
            (out ? `<pre class="ctr-code">${escHtml(out.slice(0, 2000))}</pre>` : '') +
            (err ? `<pre class="ctr-code ctr-stderr">${escHtml(err.slice(0, 500))}</pre>` : '');
    }

    // search_knowledge — { results: [{ id, display_name, filename, snippet, cite }] }
    if (toolName === 'search_knowledge' || (data?.results && data.results[0]?.filename)) {
        const results = data.results || [];
        if (!results.length) {
            return `<span style="opacity:.5">${escHtml(data.message || '未找到相关文档')}</span>`;
        }
        return results.slice(0, 12).map(r => {
            const title = r.display_name || r.filename || '(未命名)';
            const ref = r.id != null ? String(r.id) : (r.filename || title);
            return `<div class="ctr-item">
                <div class="ctr-title">
                    <a class="chat-kb-link" href="#" ${controls.click(event => { event.preventDefault(); event.stopPropagation(); openKnowledgeDocFromChat(ref); })} title="打开知识库文档">${escHtml(title)}</a>
                    <span class="ctr-kb-scope">${escHtml(r.scope || '')}</span>
                </div>
                ${r.snippet ? `<div class="ctr-snippet">${_formatKbSnippet(r.snippet)}</div>` : ''}
            </div>`;
        }).join('') + (results.length > 12 ? `<div style="opacity:.5">… 共 ${results.length} 条</div>` : '');
    }

    // search_ticket_history
    if (Array.isArray(data) && data[0]?.title) {
        return data.slice(0, 10).map(r =>
            `<div class="ctr-item"><div class="ctr-title">${escHtml(r.title || '')}</div><div class="ctr-snippet">${escHtml((r.content || r.snippet || '').slice(0, 150))}</div></div>`
        ).join('');
    }

    // glob / list_directory
    if (Array.isArray(data) && typeof data[0] === 'string') {
        return `<pre class="ctr-code">${escHtml(data.slice(0, 50).join('\n'))}${data.length > 50 ? '\n… 共 ' + data.length + ' 项' : ''}</pre>`;
    }

    // 通用 fallback
    const str = typeof data === 'string' ? data : JSON.stringify(data, null, 2);
    return `<pre class="ctr-code">${escHtml(str.slice(0, 2000))}</pre>`;
}

export {
    _CLI_TASKS_MEM, _TASKS_BY_ID, _TICKET_CMD_REF, _TICKET_TASK_INDEX,
    _applyTicketLiveStreamToTasks, _buildTicketTasksFromLogs, _clearOldCliTasks, _cliClearMem,
    _cliSessionAdoptTurnId, _cliSessionBegin, _cliTaskRegister, _cliTaskUpdate,
    _closeTasksSplitPane, _detailTaskId, _formatAicrIssues, _formatToolResult,
    _isSyntheticTicketRun, _jumpToCliTask, _logTaskId, _markTicketRunStopped,
    _openLocalImageFile, _openTasksPanel, _openTicketTasksPanel, _refreshTasksPanel,
    _renderCliTaskOutput, _restoreTasksPanelWidth, _selectTaskItem, _setTasksFilter,
    _settleRunningSessionCliTasks, _syncRunningCliTasksForProject, _syncTasksHostBtn,
    _taskStatusIsLive, _tasksPanelResizeStart, _tasksSearch, _ticketIdForTask, _toggleTasksHost,
    _updateRunningTasksPill, showToolOutputModal,
};
