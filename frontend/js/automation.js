import { API } from '../app.js';
import { closeModal, openModal, showToast } from './agents.js';
import { api, requestRaw } from './api.js';
import { _buildAnyActionCardHtml, _renderConfirmProjectCard } from './chat-compose.js';
import { scrollChatToBottom } from './commands.js';
import { createListControls, createRenderActions, uiNode } from './dom/list-controls.js';
import { _CLI_ICONS } from './model-settings.js';
import { projectState } from './state.js';

// ==================== 自动化面板 ====================

const automationPanel = { frequency: 'daily', model: 'auto' };
const automationControls = createListControls();

// ── 格式化工具 ──

function _formatNextRun(nextRunAt) {
    if (!nextRunAt) return '';
    const diff = new Date(nextRunAt) - Date.now();
    if (diff <= 0) return '即将运行';
    const min = Math.floor(diff / 60000);
    const hr  = Math.floor(min / 60);
    const day = Math.floor(hr / 24);
    if (day >= 1) return `${day} 天后运行`;
    if (hr >= 1)  return `${hr} 小时后运行`;
    return `${min} 分钟后运行`;
}

function _formatRunAgo(ts) {
    if (!ts) return '';
    const diff = Date.now() - new Date(ts);
    const min  = Math.floor(diff / 60000);
    const hr   = Math.floor(min / 60);
    const day  = Math.floor(hr / 24);
    if (day >= 1) return `${day} 天前`;
    if (hr >= 1)  return `${hr} 小时前`;
    if (min >= 1) return `${min} 分钟前`;
    return '刚刚';
}

function _statusIcon(status) {
    return status === 'success' ? '✅ 成功' : status === 'failed' ? '❌ 失败' : '⏳ 运行中';
}

// ── 加载面板 ──

async function loadAutomationPanel() {
    const pid = projectState.currentProject?.id;
    if (!pid) return;
    await Promise.all([
        loadAutomationTemplates(),
        loadAutomationTasks(pid),
        loadAutomationRuns(pid),
    ]);
}

async function loadAutomationTemplates() {
    try {
        const d = await requestRaw(`${API}/automation/templates`).then(r => r.json());
        renderAutomationTemplates(d.templates || []);
    } catch { renderAutomationTemplates([]); }
}

function renderAutomationTemplates(templates) {
    const grid = document.getElementById('automationTemplatesGrid');
    if (!grid) return;
    automationControls.replace(grid, templates.map(t => {
        const card = uiNode('div', 'automation-template-card');
        card.append(uiNode('div', 'automation-template-icon', t.icon || '⚡'),
            uiNode('div', 'automation-template-name', t.name), uiNode('div', 'automation-template-desc', t.description));
        return automationControls.bind(card, () => showAddAutomationModal(t));
    }));
}

async function loadAutomationTasks(projectId) {
    try {
        const d = await requestRaw(`${API}/automation/tasks?project_id=${projectId}`).then(r => r.json());
        renderAutomationTasks(d.tasks || []);
    } catch { renderAutomationTasks([]); }
}

function renderAutomationTasks(tasks) {
    const list  = document.getElementById('automationTaskList');
    const empty = document.getElementById('automationTaskEmpty');
    const count = document.getElementById('automationTaskCount');
    if (!list) return;
    if (count) count.textContent = tasks.length;
    if (empty) empty.style.display = tasks.length ? 'none' : '';
    automationControls.replace(list, tasks.map(t => {
        const card = uiNode('div', 'automation-task-card' + (t.enabled ? '' : ' disabled'));
        card.id = 'atask-' + t.id;
        const dotClass = !t.enabled ? ' disabled' : t.last_run_status === 'running' ? ' running' : '';
        const info = uiNode('div', 'automation-task-info');
        const meta = uiNode('div', 'automation-task-meta');
        meta.append(uiNode('span', 'automation-task-project', _getProjectName(t.project_id)),
            uiNode('span', 'automation-task-schedule', t.schedule_label || t.cron_expr));
        info.append(uiNode('div', 'automation-task-name', t.name), meta);
        const actions = uiNode('div', 'automation-task-actions');
        const run = automationControls.bind(uiNode('button', 'automation-task-btn', '▶ 立即'), () => runAutomationNow(t.id));
        run.title = '立即执行';
        actions.append(run, automationControls.bind(uiNode('button', 'automation-task-btn', t.enabled ? '禁用' : '启用'),
            () => toggleAutomationTask(t.id, t.enabled ? 0 : 1)),
            automationControls.bind(uiNode('button', 'automation-task-btn danger', '删除'), () => deleteAutomationTask(t.id, t.name)));
        card.append(uiNode('div', 'automation-task-status-dot' + dotClass), info,
            uiNode('div', 'automation-task-next', _formatNextRun(t.next_run_at)), actions);
        return card;
    }));
}

async function loadAutomationRuns(projectId) {
    try {
        const d = await requestRaw(`${API}/automation/runs?project_id=${projectId}&limit=30`).then(r => r.json());
        renderAutomationRuns(d.runs || []);
    } catch { renderAutomationRuns([]); }
}

function renderAutomationRuns(runs) {
    const list  = document.getElementById('automationRunList');
    const empty = document.getElementById('automationRunEmpty');
    if (!list) return;
    if (empty) empty.style.display = runs.length ? 'none' : '';
    automationControls.replace(list, runs.map(r => automationRunRow(r, _formatRunAgo(r.started_at))));
}

function automationRunRow(run, timeLabel) {
    const row = uiNode('div', 'automation-run-row');
    const status = ['running','success','failed'].includes(run.status) ? run.status : 'running';
    row.append(uiNode('span', 'automation-run-status ' + status, _statusIcon(status)),
        uiNode('span', 'automation-run-name', run.task_name), uiNode('span', 'automation-run-project', _getProjectName(run.project_id)),
        uiNode('span', 'automation-run-time', timeLabel));
    if (run.error_msg) row.append(automationControls.bind(uiNode('button', 'automation-run-detail-btn', '查看错误'),
        () => showAutomationRunDetail(run)));
    return row;
}

function _getProjectName(projectId) {
    const p = (window._projectList || []).find(p => p.id === projectId);
    return p ? p.name : (projectId || '').slice(0, 8);
}

// ── 操作 ──

async function runAutomationNow(taskId) {
    // 乐观更新状态点为 running
    const card = document.getElementById(`atask-${taskId}`);
    if (card) {
        const dot = card.querySelector('.automation-task-status-dot');
        if (dot) { dot.className = 'automation-task-status-dot running'; }
    }
    try {
        await api(`/automation/tasks/${encodeURIComponent(taskId)}/run-now`, { method: 'POST' });
        showToast('任务已触发执行', 'success');
    } catch {
        showToast('触发失败', 'error');
        if (projectState.currentProject?.id) await loadAutomationTasks(projectState.currentProject.id);
    }
}

async function toggleAutomationTask(taskId, enable) {
    const endpoint = enable ? 'enable' : 'disable';
    try {
        await api(`/automation/tasks/${encodeURIComponent(taskId)}/${endpoint}`, { method: 'POST' });
        await loadAutomationTasks(projectState.currentProject?.id);
    } catch { showToast('操作失败', 'error'); }
}

async function deleteAutomationTask(taskId, name) {
    if (!confirm(`确定删除自动化任务「${name}」？此操作不可撤销。`)) return;
    try {
        await api(`/automation/tasks/${encodeURIComponent(taskId)}`, { method: 'DELETE' });
        showToast('任务已删除', 'success');
        await loadAutomationTasks(projectState.currentProject?.id);
    } catch { showToast('删除失败', 'error'); }
}

function showAutomationRunDetail(run) {
    const msg = run.error_msg || run.result_msg || '无详情';
    alert(`运行详情\n\n${msg}`);
}

// ── SSE 回调 ──

function onAutomationTaskStarted(data) {
    const card = document.getElementById(`atask-${data.task_id}`);
    if (card) {
        const dot = card.querySelector('.automation-task-status-dot');
        if (dot) dot.className = 'automation-task-status-dot running';
        const next = card.querySelector('.automation-task-next');
        if (next) next.textContent = '运行中…';
    }
}

function onAutomationTaskFinished(data) {
    // 刷新任务卡片
    const pid = projectState.currentProject?.id;
    if (pid) {
        loadAutomationTasks(pid);
        // 在运行记录顶部插入新行
        const list  = document.getElementById('automationRunList');
        const empty = document.getElementById('automationRunEmpty');
        if (list && document.getElementById('tab-automation')?.classList.contains('active')) {
            if (empty) empty.style.display = 'none';
            const row = automationRunRow({...data, project_id:pid}, '刚刚');
            list.prepend(row);
        }
    }
    showToast(`自动化任务「${data.task_name}」${data.status === 'success' ? '执行完成' : '执行失败'}`, data.status === 'success' ? 'success' : 'error');
}

// ── 添加弹窗 ──

function showAddAutomationModal(template) {
    // 先填充项目列表
    _fillAutoWorkspaceDropdown();

    // 重置表单
    document.getElementById('autoName').value     = template?.name    || '';
    document.getElementById('autoPrompt').value   = template?.prompt  || '';
    document.getElementById('autoProjectId').value = projectState.currentProject?.id || '';
    document.getElementById('autoWorkspaceLabel').textContent = projectState.currentProject?.name || '+ 选择项目';

    // 频率
    const freq = template?.schedule_type || 'daily';
    switchAutoFreq(freq);

    // 如果模板有 cron，解析填充
    if (template?.cron_expr && freq === 'daily') {
        _parseCronToDaily(template.cron_expr);
    }
    if (template?.cron_expr && freq === 'interval') {
        _parseCronToInterval(template.cron_expr);
    }

    selectAutoModel('auto', 'Auto');
    document.getElementById('autoValidFrom').value  = '';
    document.getElementById('autoValidUntil').value = '';

    openModal('automationModal');
}

function closeAutomationModal() {
    closeModal('automationModal');
}

function _fillAutoWorkspaceDropdown() {
    const dd = document.getElementById('autoWorkspaceDropdown');
    if (!dd) return;
    const projects = window._projectList || [];
    const options = projects.map(p => automationControls.bind(uiNode('div', 'automation-workspace-option', p.name),
        () => selectAutoWorkspace(p.id, p.name)));
    automationControls.replace(dd, options.length ? options : [uiNode('div', 'automation-empty', '暂无项目')]);
}

function toggleAutoWorkspaceDropdown() {
    const dd = document.getElementById('autoWorkspaceDropdown');
    if (!dd) return;
    dd.style.display = dd.style.display === 'none' ? 'block' : 'none';
}

function selectAutoWorkspace(id, name) {
    document.getElementById('autoProjectId').value = id;
    document.getElementById('autoWorkspaceLabel').textContent = name;
    document.getElementById('autoWorkspaceDropdown').style.display = 'none';
}

function toggleAutoModelDropdown() {
    const dd = document.getElementById('autoModelDropdown');
    if (!dd) return;
    dd.style.display = dd.style.display === 'none' ? 'block' : 'none';
}

function selectAutoModel(val, label) {
    automationPanel.model = val;
    document.getElementById('autoModel').value = val;
    document.getElementById('autoModelLabel').textContent = label;
    document.getElementById('autoModelDropdown').style.display = 'none';
}

function switchAutoFreq(type) {
    automationPanel.frequency = type;
    document.querySelectorAll('.automation-freq-tab').forEach(btn => {
        btn.classList.toggle('active', btn.dataset.freq === type);
    });
    document.getElementById('autoFreqDaily').style.display    = type === 'daily'    ? '' : 'none';
    document.getElementById('autoFreqInterval').style.display = type === 'interval' ? '' : 'none';
    document.getElementById('autoFreqOnce').style.display     = type === 'once'     ? '' : 'none';
}



// 周几按钮切换


// ── cron 构造 ──

function _buildCronExpr() {
    if (automationPanel.frequency === 'daily') {
        const time = document.getElementById('autoTimeDaily').value || '09:00';
        const [hh, mm] = time.split(':');
        const activeDays = [...document.querySelectorAll('.weekday-btn.active')].map(b => b.dataset.day);
        const dayStr = activeDays.length === 7 || activeDays.length === 0
            ? '*'
            : activeDays.sort((a,b) => a-b).join(',');
        return { cron_expr: `${parseInt(mm)} ${parseInt(hh)} * * ${dayStr}`, schedule_type: 'daily' };
    }
    if (automationPanel.frequency === 'interval') {
        const val  = parseInt(document.getElementById('autoIntervalValue').value) || 1;
        const unit = document.getElementById('autoIntervalUnit').value;
        if (unit === 'minute') return { cron_expr: `*/${val} * * * *`,   schedule_type: 'interval' };
        if (unit === 'hour')   return { cron_expr: `0 */${val} * * *`,   schedule_type: 'interval' };
        if (unit === 'day')    return { cron_expr: `0 0 */${val} * *`,   schedule_type: 'interval' };
    }
    if (automationPanel.frequency === 'once') {
        const dt = document.getElementById('autoOnceTime').value;
        return { cron_expr: null, schedule_type: 'once', run_at: dt };
    }
    return { cron_expr: null, schedule_type: 'daily' };
}

function _buildScheduleLabel() {
    if (automationPanel.frequency === 'daily') {
        const time = document.getElementById('autoTimeDaily').value || '09:00';
        const activeDays = [...document.querySelectorAll('.weekday-btn.active')].map(b => b.dataset.day);
        const dayNames = {1:'周一',2:'周二',3:'周三',4:'周四',5:'周五',6:'周六',0:'周日'};
        const dayStr = activeDays.length >= 7 ? '每天' : activeDays.map(d => dayNames[d]).join('、');
        return `每天 ${time}  ${dayStr}`;
    }
    if (automationPanel.frequency === 'interval') {
        const val  = document.getElementById('autoIntervalValue').value || 1;
        const unit = document.getElementById('autoIntervalUnit').value;
        const unitMap = { minute: '分钟', hour: '小时', day: '天' };
        return `每 ${val} ${unitMap[unit] || unit}`;
    }
    if (automationPanel.frequency === 'once') {
        return `单次：${document.getElementById('autoOnceTime').value || ''}`;
    }
    return '';
}

function _parseCronToDaily(cron) {
    try {
        const parts = cron.trim().split(/\s+/);
        if (parts.length < 5) return;
        const [min, hr] = parts;
        const hh = String(parseInt(hr)).padStart(2,'0');
        const mm = String(parseInt(min)).padStart(2,'0');
        document.getElementById('autoTimeDaily').value = `${hh}:${mm}`;
        if (parts[4] && parts[4] !== '*') {
            const days = parts[4].split(',');
            document.querySelectorAll('.weekday-btn').forEach(btn => {
                btn.classList.toggle('active', days.includes(btn.dataset.day));
            });
        }
    } catch {}
}

function _parseCronToInterval(cron) {
    try {
        const parts = cron.trim().split(/\s+/);
        const minPart = parts[0];
        const hrPart  = parts[1];
        if (minPart.startsWith('*/')) {
            document.getElementById('autoIntervalValue').value = minPart.slice(2);
            document.getElementById('autoIntervalUnit').value  = 'minute';
        } else if (hrPart && hrPart.startsWith('*/')) {
            document.getElementById('autoIntervalValue').value = hrPart.slice(2);
            document.getElementById('autoIntervalUnit').value  = 'hour';
        }
    } catch {}
}

async function submitAddAutomation() {
    const name      = document.getElementById('autoName').value.trim();
    const projectId = document.getElementById('autoProjectId').value;
    const prompt    = document.getElementById('autoPrompt').value.trim();

    if (!name)      { showToast('请填写名称', 'error'); return; }
    if (!projectId) { showToast('请选择工作空间', 'error'); return; }
    if (!prompt)    { showToast('请填写提示词', 'error'); return; }

    const { cron_expr, schedule_type, run_at } = _buildCronExpr();
    if (schedule_type !== 'once' && !cron_expr) {
        showToast('请配置执行频率', 'error'); return;
    }

    const body = {
        project_id:     projectId,
        name,
        prompt,
        model:          automationPanel.model || 'auto',
        schedule_type,
        cron_expr:      cron_expr || run_at || null,
        schedule_label: _buildScheduleLabel(),
        valid_from:     document.getElementById('autoValidFrom').value  || null,
        valid_until:    document.getElementById('autoValidUntil').value || null,
        enabled:        1,
    };

    try {
        const res = await requestRaw(`${API}/automation/tasks`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
        });
        if (!res.ok) {
            const err = await res.json();
            showToast(err.detail || '创建失败', 'error');
            return;
        }
        showToast('自动化任务已创建', 'success');
        closeAutomationModal();
        await loadAutomationTasks(projectId);
    } catch (e) {
        showToast('请求失败: ' + e.message, 'error');
    }
}

// ── MCP Action 卡片注入 ──────────────────────────────────────────────────────
// SSE chat_mcp_action 事件收到后，在聊天窗口追加一个 assistant 气泡并渲染卡片

function appendMcpActionCard(action) {
    const container = document.getElementById('chatMessages');
    if (!container) return;

    // 同 title/name 已有确认卡则跳过（SSE + 流式 ActionEvent 双通道）
    const title = (action.title || action.name || '').trim();
    if (title) {
        const dup = [...container.querySelectorAll('.chat-confirm-card[data-title], .chat-confirm-project-card[data-name]')]
            .some(el => (el.dataset.title || el.dataset.name || '').trim() === title);
        if (dup) return;
    }

    // confirm_project：_buildAnyActionCardHtml 会直接渲染并返回占位串，勿再塞进气泡
    if (action.type === 'confirm_project') {
        _renderConfirmProjectCard(action);
        scrollChatToBottom();
        return;
    }

    const controls = createRenderActions();
    const actionHtml = _buildAnyActionCardHtml(controls, action);
    if (!actionHtml || actionHtml === '__rendered__') return;

    const bubble = document.createElement('div');
    bubble.className = 'chat-msg assistant';
    const avatarIcon = _CLI_ICONS[window._currentCliType || 'codebuddy'] || _CLI_ICONS['codebuddy'];
    controls.mount(bubble, `
        <div class="chat-msg-avatar">${avatarIcon}</div>
        <div class="chat-msg-content">
            <div class="chat-msg-bubble">${actionHtml}</div>
        </div>
    `);
    // 确保确认卡带上 messageId（流式 flush / 迟到绑定都能点确认后落库）
    const card = bubble.querySelector('[data-title]');
    if (card && action._message_id && !card.dataset.messageId) {
        card.dataset.messageId = action._message_id;
    }
    container.appendChild(bubble);
    scrollChatToBottom();
}

export function initAutomation() {
    document.addEventListener('click', (e) => {
        if (!e.target.closest('#autoWorkspaceSelector')) {
            const dd = document.getElementById('autoWorkspaceDropdown');
            if (dd) dd.style.display = 'none';
        }
        if (!e.target.closest('.automation-model-select')) {
            const dd = document.getElementById('autoModelDropdown');
            if (dd) dd.style.display = 'none';
        }
    });
    document.addEventListener('click', (e) => {
        if (e.target.classList.contains('weekday-btn')) {
            e.target.classList.toggle('active');
        }
    });
}

export {
    appendMcpActionCard,
    closeAutomationModal,
    loadAutomationPanel,
    onAutomationTaskFinished,
    onAutomationTaskStarted,
    selectAutoModel,
    showAddAutomationModal,
    submitAddAutomation,
    switchAutoFreq,
    toggleAutoModelDropdown,
    toggleAutoWorkspaceDropdown,
};
