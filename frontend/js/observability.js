import { API } from '../app.js';
import { renderLogItem } from './activity-log.js';
import { appendLogEntry, showToast } from './agents.js';
import { api, requestRaw } from './api.js';
import { _chatThinkingAppend, _extractCliToolName, _updateCliThinkingStep } from './chat-compose.js';
import { openKnowledgeDocFromChat } from './chat-files.js';
import {
    _CLI_TASKS_MEM, _cliTaskRegister, _cliTaskUpdate, _renderCliTaskOutput,
    _updateRunningTasksPill,
} from './chat-thinking.js';
import { scrollChatToBottom } from './commands.js';
import { createRenderActions } from './dom/list-controls.js';
import { globalEventListeners } from './sse.js';
import { escHtml, escapeHtml } from './dom/text.js';
import { switchTab } from './navigation.js';
import { chatState, projectState } from './state.js';
import { openTicketDrawer } from './ticket-drawer.js';
import { formatTime } from './workspace-files.js';

// ==================== 系统指标条 ====================
let _processingPanelOpen = false;
let _asyncTasksPanelOpen = false;
let _aiGenTasksPanelOpen = false;


function _setMetric(id, value, level) {
    const el = document.getElementById('metric-' + id);
    const valEl = document.getElementById('mv-' + id);
    if (!el || !valEl) return;
    valEl.textContent = value;
    el.classList.remove('metric-ok', 'metric-warn', 'metric-danger');
    if (level) el.classList.add('metric-' + level);
}

async function refreshMetrics() {
    try {
        const resp = await requestRaw('/api/metrics');
        if (!resp.ok) return;
        const d = await resp.json();

        // 处理中工单
        const proc = d.processing ?? 0;
        chatState.runningMetricsProcessing = proc;
        _updateRunningTasksPill();
        _setMetric('processing', proc,
            proc >= 10 ? 'danger' : proc >= 3 ? 'warn' : proc > 0 ? 'ok' : null);

        // asyncio 任务
        const tasks = d.asyncio_tasks ?? 0;
        _setMetric('tasks', tasks,
            tasks >= 50 ? 'danger' : tasks >= 20 ? 'warn' : null);

        // LLM 并发
        const llm = d.llm_pending ?? 0;
        _setMetric('llm', llm,
            llm >= 5 ? 'danger' : llm >= 3 ? 'warn' : llm > 0 ? 'ok' : null);

        // 内存
        const mem = d.mem_mb ?? 0;
        _setMetric('mem', mem ? `${mem}MB` : '—',
            mem >= 1500 ? 'danger' : mem >= 800 ? 'warn' : null);

        // DB 响应
        const db = d.db_ms ?? 0;
        _setMetric('db', db ? `${db}ms` : '—',
            db >= 100 ? 'danger' : db >= 30 ? 'warn' : db > 0 ? 'ok' : null);

        // WAL
        const wal = d.wal_kb ?? 0;
        _setMetric('wal', wal >= 1024 ? `${(wal/1024).toFixed(1)}MB` : `${wal}KB`,
            wal >= 5120 ? 'danger' : wal >= 1024 ? 'warn' : null);

        // 今日 LLM 费用
        const cost = d.cost_today_usd ?? 0;
        _setMetric('cost',
            cost >= 1 ? `$${cost.toFixed(2)}` : cost >= 0.01 ? `$${cost.toFixed(3)}` : `$${cost.toFixed(4)}`,
            cost >= 5 ? 'danger' : cost >= 1 ? 'warn' : cost > 0 ? 'ok' : null
        );

        // AI 任务总数徽标
        _setMetric('aigen', d.ai_gen_tasks ?? 0,
            (d.ai_gen_tasks ?? 0) > 0 ? 'ok' : null);

        // 三个明细面板打开时跟随 5s 轮询重新渲染（与 hooksPanel 同频）
        if (_processingPanelOpen) _loadProcessingPanel();
        if (_asyncTasksPanelOpen) _loadAsyncTasksPanel();
        if (_aiGenTasksPanelOpen) _loadAiGenTasksPanel();
    } catch (_) {}
}

// 每 5 秒刷新一次，页面加载后启动



// ==================== 全局 SSE 频道（全局聊天 AI 工具日志）====================

let _globalEventSource = null;

function connectGlobalSSE() {
    if (_globalEventSource) return;
    try {
        _globalEventSource = new EventSource(`${API}/events/global`);
        _globalEventSource.addEventListener('log_added', (e) => {
            const data = JSON.parse(e.data);
            // 同时推到项目日志面板（如果在项目内）和全局日志面板
            appendLogEntry(data);
            _appendGlobalLogEntry(data);
        });
        _globalEventSource.addEventListener('agent_alert', (e) => {
            const data = JSON.parse(e.data);
            _onAgentAlert(data);
        });
        // 其他模块登记的全局频道事件（如聊天即时生视频的 video_generated）
        for (const [type, listener] of globalEventListeners) {
            _globalEventSource.addEventListener(type, e => listener(e));
        }
        _globalEventSource.addEventListener('cli_task_start', (e) => {
            const d = JSON.parse(e.data);
            _cliTaskRegister(d.task_id, d.title, d.tool || 'run_command', 'running');
            if (chatState.chatSending) {
                _chatThinkingAppend({
                    step: 'start',
                    tool: _extractCliToolName(d.tool || d.title || 'run_command'),
                    args_hint: d.title || '',
                    task_id: d.task_id,
                });
            }
        });
        _globalEventSource.addEventListener('cli_task_line', (e) => {
            const d = JSON.parse(e.data);
            const t = _CLI_TASKS_MEM[d.task_id];
            if (t) {
                t.output = (t.output || '') + d.line + '\n';
                const outputEl = document.getElementById('tasksPanelOutput');
                if (outputEl && chatState.cliActiveTaskId === d.task_id) {
                    _renderCliTaskOutput(d.task_id, outputEl);
                }
            }
        });
        _globalEventSource.addEventListener('cli_task_done', (e) => {
            const d = JSON.parse(e.data);
            const t = _CLI_TASKS_MEM[d.task_id];
            _cliTaskUpdate(d.task_id, d.status, t?.output || '', (d.duration_s || 0) * 1000);
            if (chatState.chatSending) _updateCliThinkingStep(d.task_id, d.status, d.duration_s);
        });
        _globalEventSource.onerror = () => {
            _globalEventSource?.close();
            _globalEventSource = null;
            setTimeout(connectGlobalSSE, 30000);
        };
    } catch (e) {
        console.warn('[GlobalSSE] 连接失败:', e);
    }
}

// 页面加载后连接全局 SSE


// ─── 全局日志面板（projectListPage 底部）───────────────────────────────────

let _globalLogAutoScroll = true;
let _globalLogCount = 0;
let _globalLogSince = null;   // 轮询游标：上次拉取的最新时间
let _globalLogTimer = null;

async function _pollGlobalLogs() {
    try {
        const url = _globalLogSince
            ? `${API}/hooks/global-logs?since=${encodeURIComponent(_globalLogSince)}&limit=20`
            : `${API}/hooks/global-logs?limit=20`;
        const data = await requestRaw(url).then(r => r.json());
        const logs = (data.logs || []).reverse(); // 时间正序
        if (logs.length > 0) {
            // 更新游标为最新时间
            _globalLogSince = logs[logs.length - 1].created_at;
            logs.forEach(l => _appendGlobalLogEntry(l));
        } else if (!_globalLogSince) {
            // 首次查询：记录游标防止下次重复拉全量
            _globalLogSince = data.since;
        }
    } catch (_) {}
}

function startGlobalLogPolling() {
    if (_globalLogTimer) return;
    setTimeout(_pollGlobalLogs, 1000); // 延迟 1s 再拉第一次，不影响页面渲染
    _globalLogTimer = setInterval(_pollGlobalLogs, 10000); // 10s 一次，不影响输入响应
}

function stopGlobalLogPolling() {
    if (_globalLogTimer) { clearInterval(_globalLogTimer); _globalLogTimer = null; }
}

function _appendGlobalLogEntry(log) {
    // 使用 requestIdleCallback 在浏览器空闲时更新 DOM，避免卡输入
    const doAppend = () => {
        const entries = document.getElementById('globalLogPanelEntries');
        if (!entries) return;
        const empty = entries.querySelector('.log-panel-empty');
        if (empty) empty.remove();

        const controls = createRenderActions();
        const el = controls.append(entries, renderLogItem(controls, log));
        if (!el) return;

        // 最多保留 200 条
        while (entries.children.length > 200) entries.removeChild(entries.firstChild);

        // 角标
        _globalLogCount++;
        const badge = document.getElementById('globalLogPanelBadge');
        if (badge) { badge.style.display = ''; badge.textContent = _globalLogCount; }

        // 自动滚动
        if (_globalLogAutoScroll) entries.scrollTop = entries.scrollHeight;
    };
    // 优先用 requestIdleCallback，降级用 setTimeout(0)
    if (typeof requestIdleCallback !== 'undefined') {
        requestIdleCallback(doAppend, { timeout: 2000 });
    } else {
        setTimeout(doAppend, 0);
    }
}

function filterGlobalLogPanel() {
    const levelFilter = (document.getElementById('globalLogLevelFilter')?.value || '').toLowerCase();
    const kw = (document.getElementById('globalLogSearchInput')?.value || '').trim().toLowerCase();
    const entries = document.getElementById('globalLogPanelEntries');
    if (!entries) return;
    entries.querySelectorAll('.log-entry, .log-item').forEach(el => {
        const text = (el.textContent || '').toLowerCase();
        let show = true;
        if (levelFilter && !text.includes(levelFilter)) show = false;
        if (kw && !text.includes(kw)) show = false;
        el.style.display = show ? '' : 'none';
    });
}

function clearGlobalLogPanel() {
    const entries = document.getElementById('globalLogPanelEntries');
    if (entries) entries.innerHTML = '<div class="log-panel-empty">等待 AI 助手日志...</div>';
    _globalLogCount = 0;
    const badge = document.getElementById('globalLogPanelBadge');
    if (badge) badge.style.display = 'none';
}

function toggleGlobalLogPanel() {
    const body   = document.getElementById('globalLogPanelBody');
    const toggle = document.getElementById('globalLogPanelToggle');
    const panel  = document.getElementById('globalLogPanel');
    if (!body) return;
    const collapsed = body.style.display === 'none';
    body.style.display = collapsed ? '' : 'none';
    if (toggle) toggle.textContent = collapsed ? '▼' : '▲';
    if (panel)  panel.classList.toggle('collapsed', !collapsed);
}

// 拖拽调整高度（复用 logPanel 同款逻辑）


// ==================== Hook 可观测性 ====================

let _hooksPanelOpen = false;

async function refreshHooksMetric() {
    try {
        const d = await requestRaw('/api/hooks/status').then(r => r.json());
        const total  = d.today_calls  || 0;
        const errors = d.today_errors || 0;
        const count  = d.hook_count   || 0;
        const hasErr = errors > 0;
        _setMetric('hooks',
            `${count} | ${total}次`,
            hasErr ? 'warn' : count > 0 ? 'ok' : null
        );
        if (_hooksPanelOpen) _renderHooksPanel(d);
    } catch (_) {}
}

function toggleHooksPanel() {
    _hooksPanelOpen = !_hooksPanelOpen;
    const panel = document.getElementById('hooksPanel');
    if (!panel) return;
    panel.style.display = _hooksPanelOpen ? '' : 'none';
    if (_hooksPanelOpen) {
        _loadHooksPanel();
        // 定位到指标条下方
        const anchor = document.getElementById('metric-hooks');
        if (anchor) {
            const rect = anchor.getBoundingClientRect();
            panel.style.top  = (rect.bottom + 4) + 'px';
            panel.style.right = (window.innerWidth - rect.right) + 'px';
        }
    }
}

async function _loadHooksPanel() {
    try {
        const [status, stats] = await Promise.all([
            requestRaw('/api/hooks/status').then(r => r.json()),
            requestRaw('/api/hooks/stats?hours=1').then(r => r.json()),
        ]);
        _renderHooksPanel(status, stats);
    } catch (e) {
        document.getElementById('hooksPanelBody').innerHTML =
            `<div style="color:var(--error);padding:8px;font-size:12px;">加载失败: ${escHtml(e.message)}</div>`;
    }
}

function _renderHooksPanel(status, stats) {
    const body = document.getElementById('hooksPanelBody');
    if (!body) return;

    const hooks = status.hooks || [];
    const shellLimits = status.shell_limits || {};
    const byTool = (stats?.by_tool || []).slice(0, 8);

    // ── Hook 列表 ──
    let html = `<div class="hooks-section-title">⚡ 已注册 Hook（${hooks.length} 个）</div>`;
    if (hooks.length === 0) {
        html += `<div class="hooks-empty">暂无注册的 Hook</div>`;
    } else {
        html += `<table class="hooks-table">
            <thead><tr><th>名称</th><th>调用</th><th>失败</th><th>均耗时</th><th>最后执行</th></tr></thead>
            <tbody>`;
        hooks.forEach(h => {
            const errClass = h.errors > 0 ? ' style="color:var(--error)"' : '';
            const statusIcon = h.errors > 0 ? '❌' : h.calls > 0 ? '✅' : '⬜';
            html += `<tr>
                <td>${statusIcon} <code>${escHtml(h.name)}</code></td>
                <td>${h.calls}</td>
                <td${errClass}>${h.errors}</td>
                <td>${h.avg_ms ? h.avg_ms + 'ms' : '—'}</td>
                <td>${h.last_at ? formatTime(h.last_at) : '—'}</td>
            </tr>`;
        });
        html += `</tbody></table>`;
    }

    // ── Shell 限流 ──
    const limitEntries = Object.entries(shellLimits);
    if (limitEntries.length > 0) {
        html += `<div class="hooks-section-title" style="margin-top:12px;">🛡️ Shell 限流计数（上限 ${Object.values(shellLimits)[0]?.limit || 50}/Ticket）</div>`;
        limitEntries.forEach(([tid, info]) => {
            const pct   = info.pct || 0;
            const color = pct >= 90 ? 'var(--error)' : pct >= 60 ? 'var(--warning)' : 'var(--success)';
            const warn  = pct >= 90 ? ' ⚠️' : '';
            html += `<div class="hooks-limit-row">
                <span class="hooks-limit-tid">#${tid.slice(-6)}</span>
                <div class="hooks-limit-bar-wrap">
                    <div class="hooks-limit-bar" style="width:${pct}%;background:${color};"></div>
                </div>
                <span class="hooks-limit-val" style="color:${color}">${info.count}/${info.limit}${warn}</span>
            </div>`;
        });
    }

    // ── 工具调用 TOP ──
    if (byTool.length > 0) {
        const maxCalls = byTool[0].calls || 1;
        html += `<div class="hooks-section-title" style="margin-top:12px;">📊 近 1 小时工具调用</div>`;
        html += `<div class="hooks-tool-list">`;
        byTool.forEach(t => {
            const pct   = Math.round(t.calls / maxCalls * 100);
            const errBadge = t.errors > 0 ? `<span style="color:var(--error);margin-left:4px;">✗${t.errors}</span>` : '';
            html += `<div class="hooks-tool-row">
                <span class="hooks-tool-name">${escHtml(t.tool_name)}</span>
                <div class="hooks-tool-bar-wrap">
                    <div class="hooks-tool-bar" style="width:${pct}%;"></div>
                </div>
                <span class="hooks-tool-count">${t.calls}次 ${t.avg_ms}ms${errBadge}</span>
            </div>`;
        });
        html += `</div>`;
    } else {
        html += `<div class="hooks-empty" style="margin-top:8px;">近 1 小时暂无工具调用记录</div>`;
    }

    body.innerHTML = html;
}


// ==================== 顶栏「处理中 / 异步任务」下拉明细 ====================
// 照 hooksPanel 范式：点击顶栏指标块 → 锚定到按钮下方的下拉面板。
// 三个面板（hooks / processing / asyncTasks）互斥，避免叠在一起。

function _closeOtherMetricPanels(keep) {
    if (keep !== 'processing' && _processingPanelOpen) {
        _processingPanelOpen = false;
        const p = document.getElementById('processingPanel');
        if (p) p.style.display = 'none';
    }
    if (keep !== 'async' && _asyncTasksPanelOpen) {
        _asyncTasksPanelOpen = false;
        const p = document.getElementById('asyncTasksPanel');
        if (p) p.style.display = 'none';
    }
    if (keep !== 'aigen' && _aiGenTasksPanelOpen) {
        _aiGenTasksPanelOpen = false;
        const p = document.getElementById('aiGenTasksPanel');
        if (p) p.style.display = 'none';
    }
    if (typeof _hooksPanelOpen !== 'undefined' && _hooksPanelOpen) {
        _hooksPanelOpen = false;
        const hp = document.getElementById('hooksPanel');
        if (hp) hp.style.display = 'none';
    }
}

function _anchorMetricPanel(panel, anchorId) {
    const anchor = document.getElementById(anchorId);
    if (!anchor) return;
    const rect = anchor.getBoundingClientRect();
    const margin = 8;
    const vw = window.innerWidth, vh = window.innerHeight;

    // 宽度夹到视口内（小屏时不溢出）。用常量而非 offsetWidth：后者在窗口
    // 由窄变宽后会保留上次被压窄的值，面板无法恢复 480px。
    const width = Math.min(480, vw - margin * 2);
    panel.style.width = width + 'px';

    // 用 left 定位：面板左边缘对齐按钮左边缘，再向右 clamp 保证完整可见。
    // 之前用 right 定位会把面板右边缘对齐按钮右边缘，而这两个按钮在顶栏靠左，
    // 480px 宽的面板会向左延伸出视口，标题与表格左列被裁掉（截图「显示不全」）。
    let left = rect.left;
    if (left + width > vw - margin) left = vw - width - margin;
    if (left < margin) left = margin;
    panel.style.left = left + 'px';
    panel.style.right = 'auto';   // 必须清掉，否则 left+right+width 过约束

    // 垂直：按钮下方，且不超出视口底部（CSS 的 max-height 会被这里覆盖）
    let top = rect.bottom + 4;
    if (top < margin) top = margin;
    panel.style.top = top + 'px';
    panel.style.maxHeight = Math.max(160, vh - top - margin) + 'px';
}

// 窗口尺寸变化时重新锚定已打开的面板，避免 resize 后再次被裁


function toggleProcessingPanel() {
    _processingPanelOpen = !_processingPanelOpen;
    const panel = document.getElementById('processingPanel');
    if (!panel) return;
    panel.style.display = _processingPanelOpen ? '' : 'none';
    if (_processingPanelOpen) {
        _closeOtherMetricPanels('processing');
        _anchorMetricPanel(panel, 'metric-processing');
        _loadProcessingPanel();
    }
}

function toggleAsyncTasksPanel() {
    _asyncTasksPanelOpen = !_asyncTasksPanelOpen;
    const panel = document.getElementById('asyncTasksPanel');
    if (!panel) return;
    panel.style.display = _asyncTasksPanelOpen ? '' : 'none';
    if (_asyncTasksPanelOpen) {
        _closeOtherMetricPanels('async');
        _anchorMetricPanel(panel, 'metric-tasks');
        _loadAsyncTasksPanel();
    }
}

async function _loadProcessingPanel() {
    const body = document.getElementById('processingPanelBody');
    if (!body) return;
    try {
        const d = await requestRaw('/api/agents/orchestrator').then(r => r.json());
        _renderProcessingPanel(d);
    } catch (e) {
        body.innerHTML = '<div class="hooks-empty" style="color:var(--error);">加载失败: ' + escHtml(e.message) + '</div>';
    }
}

function _renderProcessingPanel(d) {
    const body = document.getElementById('processingPanelBody');
    if (!body) return;
    const active = d.active_agents || [];
    const queue = d.queue_preview || [];
    const procCount = d.processing_count ?? 0;
    const queueCount = d.queue_count ?? 0;

    let html = '<div class="hooks-section-title">⚡ 正在执行（' + active.length
        + ' 个 Agent / 并发上限 ' + (d.max_concurrent ?? '-') + '）</div>';
    if (!active.length) {
        html += '<div class="hooks-empty">当前没有正在执行的 Agent（处理中工单 ' + procCount + '）</div>';
    } else {
        html += '<table class="hooks-table"><thead><tr><th>Agent</th><th>动作</th><th>工单</th><th>耗时</th></tr></thead><tbody>';
        active.forEach(a => {
            const short = String(a.ticket_id || '').slice(-6);
            html += '<tr>'
                + '<td><code>' + escHtml(a.agent || '') + '</code></td>'
                + '<td>' + escHtml(a.action || '—') + '</td>'
                + '<td title="' + escHtml(a.ticket_title || '') + '">' + (short ? '#' + escHtml(short) : '—') + '</td>'
                + '<td>' + (a.elapsed_s != null ? a.elapsed_s + 's' : '—') + '</td>'
                + '</tr>';
        });
        html += '</tbody></table>';
    }

    html += '<div class="hooks-section-title" style="margin-top:12px;">📋 待处理队列（' + queueCount + '）</div>';
    if (!queue.length) {
        html += '<div class="hooks-empty">暂无待处理工单</div>';
    } else {
        html += '<table class="hooks-table"><thead><tr><th>工单</th><th>标题</th><th>状态</th></tr></thead><tbody>';
        queue.forEach(q => {
            html += '<tr>'
                + '<td>#' + escHtml(String(q.id || '').slice(-6)) + '</td>'
                + '<td title="' + escHtml(q.title || '') + '">' + escHtml((q.title || '').slice(0, 22)) + '</td>'
                + '<td>' + escHtml(q.status || '') + '</td>'
                + '</tr>';
        });
        html += '</tbody></table>';
        if (queueCount > queue.length) {
            html += '<div class="hooks-empty" style="margin-top:4px;">仅显示前 ' + queue.length + ' 条，共 ' + queueCount + ' 条</div>';
        }
    }
    body.innerHTML = html;
}


// ==================== 顶栏「AI 任务」明细 ====================
// 数据源：/api/ai-gen-tasks（生图/生视频统一任务表）

function toggleAiGenTasksPanel() {
    _aiGenTasksPanelOpen = !_aiGenTasksPanelOpen;
    const panel = document.getElementById('aiGenTasksPanel');
    if (!panel) return;
    panel.style.display = _aiGenTasksPanelOpen ? '' : 'none';
    if (_aiGenTasksPanelOpen) {
        _closeOtherMetricPanels('aigen');
        _anchorMetricPanel(panel, 'metric-aigen');
        _loadAiGenTasksPanel();
    }
}

async function _loadAiGenTasksPanel() {
    const body = document.getElementById('aiGenTasksPanelBody');
    if (!body) return;
    try {
        const d = await requestRaw('/api/ai-gen-tasks').then(r => r.json());
        _renderAiGenTasksPanel(d);
    } catch (e) {
        body.innerHTML = '<div class="hooks-empty" style="color:var(--error);">加载失败: ' + escHtml(e.message) + '</div>';
    }
}

// 明细列表的状态过滤：点击顶部的计数卡切换，再点一次显示全部
let _aiGenTasksStatusFilter = '';

function _aiGenStatusLabel(status) {
    return { waiting: '等待', running: '进行中', done: '完成',
             failed: '失败', tracking_lost: '跟踪中断' }[status] || status;
}

function _setAiGenTasksFilter(status) {
    _aiGenTasksStatusFilter = _aiGenTasksStatusFilter === status ? '' : status;
    _loadAiGenTasksPanel();
}

function _renderAiGenTasksPanel(d) {
    const controls = createRenderActions();
    const body = document.getElementById('aiGenTasksPanelBody');
    if (!body) return;
    const c = d.counts || {};
    const tasks = d.tasks || [];
    const filter = _aiGenTasksStatusFilter;

    // 分状态计数（可点击过滤）
    let html = '<div style="display:flex;gap:6px;margin-bottom:10px;">';
    const stats = [
        ['waiting', c.waiting || 0, 'var(--warning)'],
        ['running', c.running || 0, 'var(--primary-light, #7aa2f7)'],
        ['done', c.done || 0, 'var(--success)'],
        ['failed', c.failed || 0, 'var(--error)'],
    ];
    if (c.tracking_lost) stats.push(['tracking_lost', c.tracking_lost, 'var(--warning)']);
    const icons = { waiting: '⏳', running: '⚙️', done: '✅', failed: '❌', tracking_lost: '👁' };
    stats.forEach(([key, count, color]) => {
        const active = filter === key;
        html += '<div data-filter-status="' + key + '" ' + controls.click(() => _setAiGenTasksFilter(key))
            + ' title="点击只看「' + _aiGenStatusLabel(key) + (active ? '」，再点一次显示全部' : '」') + '"'
            + ' style="flex:1;text-align:center;padding:6px 2px;border:1px solid ' + (active ? color : 'var(--border)')
            + ';border-radius:6px;cursor:pointer;' + (active ? 'background:rgba(255,255,255,0.06);' : '') + '">'
            + '<div style="font-size:16px;font-weight:700;color:' + color + ';">' + count + '</div>'
            + '<div style="font-size:10px;' + (active ? 'color:' + color + ';' : 'color:var(--text-muted);') + '">' + icons[key] + ' ' + _aiGenStatusLabel(key) + '</div>'
            + '</div>';
    });
    html += '</div>';
    html += '<div class="hooks-empty" style="margin-bottom:8px;">累计提交 ' + (d.total ?? 0)
        + ' 个任务（下面显示最近 ' + tasks.length + ' 条'
        + (filter ? ' · 已筛选「' + _aiGenStatusLabel(filter) + '」' : '') + '）</div>';

    html += '<div class="hooks-section-title">明细</div>';
    const shown = filter ? tasks.filter(t => t.status === filter) : tasks;
    if (!shown.length) {
        html += '<div class="hooks-empty">' + (filter
            ? '最近 ' + tasks.length + ' 条里没有「' + _aiGenStatusLabel(filter) + '」状态的任务。再点一次计数卡显示全部。'
            : '暂无 AI 生成任务记录。提交一次生图或生视频后这里会有数据。') + '</div>';
        controls.mount(body, html);
        return;
    }
    const statusMeta = { waiting: ['⏳', 'var(--warning)'], running: ['⚙️', 'var(--primary-light, #7aa2f7)'],
                         done: ['✅', 'var(--success)'], failed: ['❌', 'var(--error)'],
                         tracking_lost: ['跟踪中断', 'var(--warning)'] };
    html += '<table class="hooks-table"><thead><tr><th>状态</th><th>类型</th><th>来源</th><th>任务 / 描述</th></tr></thead><tbody>';
    shown.forEach(t => {
        const sm = statusMeta[t.status] || ['•', 'var(--text-muted)'];
        const label = (t.prompt || t.id || '').slice(0, 24);
        const times = _aiTaskTimes(t);
        html += '<tr>'
            + '<td style="color:' + sm[1] + ';" title="' + escHtml(t.status === 'tracking_lost' ? '本地跟踪中断，云端结果未知' : t.status || '') + '">' + sm[0] + '</td>'
            + '<td>' + (t.kind === 'image' ? '🖼️ 图' : '🎬 视频') + '</td>'
            + '<td><code>' + escHtml((t.provider || t.source || '—').slice(0, 14)) + '</code></td>'
            + '<td title="' + escHtml(t.prompt || t.id || '') + '">' + escHtml(label)
            + (times.text ? '<div style="font-size:10px;color:var(--text-muted);margin-top:2px;white-space:nowrap;" title="' + escHtml(times.title) + '">' + escHtml(times.text) + '</div>' : '')
            + '</td>'
            + '</tr>';
    });
    html += '</tbody></table>';
    controls.mount(body, html);
}

/** 任务的时间行：发起 / 结束 / 耗时。接口给的是 ISO 串（utils.now_iso），这里只做截取显示 */
function _aiTaskTimes(t) {
    const start = t.started_at || t.queued_at || t.created_at || '';
    const end = t.finished_at || '';
    if (!start) return { text: '', title: '' };
    const shown = (ts) => {
        const m = /^(\d{4})-(\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})/.exec(String(ts));
        return m ? m[2] + ' ' + m[3] : String(ts);
    };
    const epoch = (ts) => Date.parse(String(ts).replace(' ', 'T').replace(/(\.\d{3})\d+/, '$1'));
    const a = epoch(start), b = epoch(end);
    let cost = '';
    if (end && Number.isFinite(a) && Number.isFinite(b) && b >= a) cost = ' · 耗时 ' + _fmtTaskDuration(b - a);
    const endText = end
        ? shown(end)
        : (t.status === 'running' ? '进行中' : t.status === 'waiting' ? '排队中' : '—');
    return {
        text: '发起 ' + shown(start) + ' · 结束 ' + endText + cost,
        title: '发起 ' + start + (end ? '，结束 ' + end : ''),
    };
}

function _fmtTaskDuration(ms) {
    const s = Math.round(ms / 1000);
    if (s < 60) return s + ' 秒';
    const m = Math.floor(s / 60), r = s % 60;
    if (m < 60) return r ? m + ' 分 ' + r + ' 秒' : m + ' 分钟';
    const h = Math.floor(m / 60);
    return h + ' 小时 ' + (m % 60) + ' 分';
}

async function _loadAsyncTasksPanel() {
    const body = document.getElementById('asyncTasksPanelBody');
    if (!body) return;
    try {
        const d = await requestRaw('/api/metrics/asyncio-tasks').then(r => r.json());
        _renderAsyncTasksPanel(d);
    } catch (e) {
        body.innerHTML = '<div class="hooks-empty" style="color:var(--error);">加载失败: ' + escHtml(e.message) + '</div>';
    }
}

function _renderAsyncTasksPanel(d) {
    const body = document.getElementById('asyncTasksPanelBody');
    if (!body) return;
    const tasks = d.tasks || [];
    const summary = d.summary || [];

    let html = '<div class="hooks-section-title">🧵 活跃协程（' + (d.count ?? tasks.length) + ' 个，进程内 asyncio Task）</div>';
    if (!summary.length) {
        html += '<div class="hooks-empty">暂无活跃协程</div>';
    } else {
        html += '<div style="display:flex;flex-wrap:wrap;gap:4px;margin-bottom:10px;">';
        summary.forEach(g => {
            html += '<span style="font-size:10px;padding:2px 6px;border:1px solid var(--border);border-radius:10px;white-space:nowrap;"'
                + ' title="' + escHtml(g.coro) + '"><code>' + escHtml(g.coro) + '</code> ×' + g.count + '</span>';
        });
        html += '</div>';
    }

    html += '<div class="hooks-section-title" style="margin-top:6px;">明细</div>';
    html += '<table class="hooks-table"><thead><tr><th>Task</th><th>协程</th><th>当前位置</th></tr></thead><tbody>';
    tasks.slice(0, 50).forEach(t => {
        const badge = t.self ? ' <span style="color:var(--text-muted);">(本次请求)</span>' : '';
        const canc = t.cancelling ? ' <span style="color:var(--warning);">取消中</span>' : '';
        html += '<tr>'
            + '<td><code>' + escHtml(t.name || '—') + '</code>' + badge + canc + '</td>'
            + '<td title="' + escHtml(t.coro || '') + '">' + escHtml((t.coro || '—').slice(0, 28)) + '</td>'
            + '<td title="' + escHtml(t.stack || '') + '" style="color:var(--text-muted);">' + escHtml((t.stack || '—').slice(0, 30)) + '</td>'
            + '</tr>';
    });
    html += '</tbody></table>';
    if (tasks.length > 50) {
        html += '<div class="hooks-empty" style="margin-top:4px;">仅显示前 50 条，共 ' + tasks.length + ' 条</div>';
    }
    body.innerHTML = html;
}

// Hooks 指标随 refreshMetrics 同频（每 5s）+ 单独启动



// ==================== 权限审批 UI ====================

let _permPendingCount = 0;

function renderErrorAlertCard(controls, action) {
    const bodyHtml = escapeHtml(action.body || action.title || '').replace(/\n/g, '<br>');
    const ticketId = action.ticket_id || '';
    const ticketLink = (ticketId && projectState.currentProjectId)
        ? `<div style="margin-top:8px;padding-top:7px;border-top:1px solid rgba(239,68,68,0.2);">
               <a class="action-link" style="color:rgba(239,68,68,0.8);font-size:11px;"
                  ${controls.click(() => openTicketDrawer(ticketId))} title="打开工单">
                   🔍 查看工单 #${escapeHtml(ticketId.slice(-6))} →
               </a>
           </div>`
        : '';
    const actions = Array.isArray(action.actions) ? action.actions : [];
    const btns = actions.map(a => {
        const cls = a.primary ? 'btn btn-sm btn-primary' : 'btn btn-sm';
        return `<button type="button" class="${cls}" ${controls.click((_event, node) => resolveGitPushAlert(a.id || '', node))}>${escapeHtml(a.label || a.id)}</button>`;
    }).join('');
    const btnRow = btns
        ? `<div class="git-alert-actions" style="display:flex;flex-wrap:wrap;gap:6px;margin-top:10px;">${btns}</div>`
        : '';
    const kbHits = Array.isArray(action.knowledge_hits) ? action.knowledge_hits : [];
    const kbRow = kbHits.length
        ? `<div class="git-alert-kb" style="margin-top:8px;font-size:11px;">
               知识库：${kbHits.map(h => {
                   const id = String(h.id || '');
                   const name = escapeHtml(h.display_name || h.filename || '文档');
                   return `<a class="chat-kb-link" href="#" data-kb-id="${escapeHtml(id)}" ${controls.click(event => { event.preventDefault(); openKnowledgeDocFromChat(id); })}>${name}</a>`;
               }).join(' · ')}
           </div>`
        : '';
    return `<div class="chat-action-card git-alert-card" style="border-left-color:var(--error);background:rgba(239,68,68,0.08);">
        <div class="action-title" style="color:var(--error);">${escapeHtml(action.title || '⚠️ 错误')}</div>
        <div class="action-detail" style="font-size:12px;color:var(--text-secondary);">${bodyHtml}</div>
        ${kbRow}
        ${btnRow}
        ${ticketLink}
    </div>`;
}

async function resolveGitPushAlert(actionId, btn) {
    if (!projectState.currentProjectId) {
        showToast('请先进入项目', 'warning');
        return;
    }
    if (actionId === 'open_git') {
        switchTab('settings-repo');
        return;
    }
    const wrap = btn?.closest('.git-alert-actions');
    const setBusy = (text) => {
        if (!wrap) return;
        wrap.querySelectorAll('button').forEach(b => { b.disabled = true; });
        if (btn) btn.textContent = text || '处理中…';
    };
    const setIdle = () => {
        if (!wrap) return;
        wrap.querySelectorAll('button').forEach(b => { b.disabled = false; });
    };
    try {
        if (actionId === 'push_now' || actionId === 'retry') {
            setBusy('推送中…');
            await api(`/projects/${projectState.currentProjectId}/git/push`, { method: 'POST', body: {} });
            showToast('已推送到远端', 'success');
            if (wrap) wrap.innerHTML = '<span style="color:var(--success);font-size:12px;">✓ 已推送到远端</span>';
            return;
        }
        if (actionId === 'pull_push') {
            setBusy('拉取并推送…');
            await api(`/projects/${projectState.currentProjectId}/git/push`, { method: 'POST', body: { pull_first: true } });
            showToast('已拉取并推送到远端', 'success');
            if (wrap) wrap.innerHTML = '<span style="color:var(--success);font-size:12px;">✓ 已拉取并推送</span>';
            return;
        }
        if (actionId === 'create_github') {
            setBusy('创建仓库…');
            const r = await api(`/projects/${projectState.currentProjectId}/git/ensure-github-and-push`, { method: 'POST', body: {} });
            showToast(r.remote_url ? `仓库已就绪并推送：${r.remote_url}` : '已创建仓库并推送', 'success');
            if (wrap) wrap.innerHTML = '<span style="color:var(--success);font-size:12px;">✓ 仓库已创建并推送</span>';
            return;
        }
        showToast('未知操作', 'warning');
        setIdle();
    } catch (e) {
        setIdle();
        if (btn) btn.textContent = btn.getAttribute('data-label') || '重试';
        showToast(e.message || '操作失败', 'error');
    }
}

function _onAgentAlert(data) {
    const controls = createRenderActions();
    // 1. Toast 提醒（立即可见）
    showToast(`${data.title || '⚠️ Agent 错误'}`, 'error');

    // 2. 在 AI 聊天面板插入通知气泡（让用户在对话里也能看到）
    const container = document.getElementById('chatMessages');
    if (!container) return;

    const time = formatTime(data.created_at || new Date().toISOString());
    const bubble = document.createElement('div');
    bubble.className = 'chat-msg assistant';
    controls.mount(bubble, `
        <div class="chat-msg-avatar" style="background:var(--error);color:var(--ads-c-fff);font-size:14px;">⚠</div>
        <div class="chat-msg-content">
            ${renderErrorAlertCard(controls, data)}
            <div class="chat-msg-time">${time}</div>
        </div>`);
    container.appendChild(bubble);
    scrollChatToBottom();
}

function _onPermissionRequest(data) {
    // SSE 推送到来：更新角标 + 自动弹窗
    _permPendingCount++;
    _updatePermBadge(_permPendingCount);
    showToast(`🔒 AI 请求高风险操作审批：${data.risk_label}`, 'warning');
    // 自动打开审批面板
    showPermissionModal();
}

function _updatePermBadge(count) {
    const btn = document.getElementById('permNotifyBtn');
    const badge = document.getElementById('permBadge');
    if (!btn || !badge) return;
    if (count > 0) {
        btn.style.display = '';
        badge.textContent = count;
    } else {
        btn.style.display = 'none';
    }
}

async function showPermissionModal() {
    const modal = document.getElementById('permissionModal');
    if (!modal) return;
    modal.style.display = 'flex';
    await _loadPermissionList();
}

function closePermissionModal() {
    const modal = document.getElementById('permissionModal');
    if (modal) modal.style.display = 'none';
}

async function _loadPermissionList() {
    const controls = createRenderActions();
    const listEl = document.getElementById('permList');
    if (!listEl) return;
    try {
        const res = await requestRaw(`${API}/permissions/pending`);
        const data = await res.json();
        const items = data.items || [];
        _permPendingCount = items.length;
        _updatePermBadge(_permPendingCount);

        if (items.length === 0) {
            listEl.innerHTML = '<div class="perm-empty">暂无待审批请求</div>';
            return;
        }
        controls.mount(listEl, items.map(item => `
            <div class="perm-item" id="perm-item-${item.id}">
                <div class="perm-item-header">
                    <span class="perm-tool-badge">${item.tool_name}</span>
                    <span class="perm-risk-label">⚠️ ${item.risk_label}</span>
                    <span class="perm-time">${_relativeTime(item.created_at)}</span>
                </div>
                ${item.project_id ? `<div class="perm-meta">项目: ${item.project_id.slice(0,8)}${item.ticket_id ? ' | 工单: ' + item.ticket_id.slice(-6) : ''}</div>` : ''}
                <div class="perm-actions">
                    <button class="btn btn-sm btn-danger" ${controls.click(() => resolvePermission(item.id, false))}>拒绝</button>
                    <button class="btn btn-sm btn-success" ${controls.click(() => resolvePermission(item.id, true))}>批准</button>
                </div>
            </div>
        `).join(''));
    } catch (e) {
        listEl.innerHTML = '<div class="perm-empty">加载失败</div>';
    }
}

async function resolvePermission(requestId, approved) {
    try {
        const res = await requestRaw(`${API}/permissions/${requestId}/resolve`, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({ approved }),
        });
        if (!res.ok) throw new Error(await res.text());
        const label = approved ? '已批准' : '已拒绝';
        showToast(`${label}操作请求`, approved ? 'success' : 'info');
        // 移除该条目
        const itemEl = document.getElementById(`perm-item-${requestId}`);
        if (itemEl) itemEl.remove();
        // 刷新列表
        await _loadPermissionList();
    } catch (e) {
        showToast(`操作失败: ${e.message}`, 'error');
    }
}

function _relativeTime(isoStr) {
    if (!isoStr) return '';
    const diff = Math.round((Date.now() - new Date(isoStr).getTime()) / 1000);
    if (diff < 60) return `${diff}秒前`;
    if (diff < 3600) return `${Math.floor(diff/60)}分钟前`;
    return `${Math.floor(diff/3600)}小时前`;
}

// 页面加载时轮询一次待审批（防止刷新后漏掉已 pending 的）

export function initObservability() {
    setInterval(refreshMetrics, 5000);
    refreshMetrics();
    connectGlobalSSE();
    (function _initGlobalLogResize() {
        document.addEventListener('DOMContentLoaded', () => {
            const resizer = document.getElementById('globalLogPanelResize');
            const panel   = document.getElementById('globalLogPanel');
            if (!resizer || !panel) return;
            let startY, startH;
            resizer.addEventListener('mousedown', e => {
                startY = e.clientY; startH = panel.offsetHeight;
                document.addEventListener('mousemove', onMove);
                document.addEventListener('mouseup', () => document.removeEventListener('mousemove', onMove), {once: true});
            });
            function onMove(e) {
                const newH = Math.max(80, Math.min(500, startH - (e.clientY - startY)));
                panel.style.height = newH + 'px';
            }
        });
    })();
    window.addEventListener('resize', () => {
        if (_processingPanelOpen) {
            const p = document.getElementById('processingPanel');
            if (p) _anchorMetricPanel(p, 'metric-processing');
        }
        if (_asyncTasksPanelOpen) {
            const p = document.getElementById('asyncTasksPanel');
            if (p) _anchorMetricPanel(p, 'metric-tasks');
        }
        if (_aiGenTasksPanelOpen) {
            const p = document.getElementById('aiGenTasksPanel');
            if (p) _anchorMetricPanel(p, 'metric-aigen');
        }
    });
    setInterval(refreshHooksMetric, 5000);
    refreshHooksMetric();
    (async function _initPermCheck() {
        try {
            const res = await requestRaw(`${API}/permissions/pending`);
            const data = await res.json();
            const count = (data.items || []).length;
            if (count > 0) _updatePermBadge(count);
        } catch (_) {}
    })();
}

export {
    _loadAiGenTasksPanel,
    _loadAsyncTasksPanel,
    _loadProcessingPanel,
    _onAgentAlert,
    _onPermissionRequest,
    clearGlobalLogPanel,
    closePermissionModal,
    filterGlobalLogPanel,
    renderErrorAlertCard,
    showPermissionModal,
    startGlobalLogPolling,
    stopGlobalLogPolling,
    toggleAiGenTasksPanel,
    toggleAsyncTasksPanel,
    toggleGlobalLogPanel,
    toggleHooksPanel,
    toggleProcessingPanel,
};
