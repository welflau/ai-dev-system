import { API } from '../app.js';
import { _openTicketByShortId } from './activity-log.js';
import { getArtifactIcon, getStatusLabel, loadJobCommands, showToast } from './agents.js';
import { api, requestRaw } from './api.js';
import { getStatusColor } from './commands.js';
import { createRenderActions } from './dom/list-controls.js';
import { escHtml, escapeHtml } from './dom/text.js';
import { switchTab } from './navigation.js';
import { adsShell } from './shell.js';
import { loadRequirementFilter, refreshBoard } from './projects.js';
import { loadRequirements } from './requirements.js';
import { projectState } from './state.js';
import { closeDrawer } from './ticket-artifacts.js';
import { openTicketDrawer } from './ticket-drawer.js';
import { formatDateTime, formatTime } from './workspace-files.js';

// ==================== Pipeline 视图（蓝盾风格） ====================




function openPipeline(reqId) {
    projectState.currentPipelineReqId = reqId;
    switchTab('pipeline');
    loadPipeline(reqId);
}

async function loadPipeline(reqId, opts = {}) {
    if (!projectState.currentProjectId || !reqId) return;
    const stagesRow = document.getElementById('pipelineStagesRow');
    const jobPanelOpen = document.getElementById('pipelineJobLogPanel')?.classList.contains('active');
    const keepJobLog = opts.keepJobLog || (jobPanelOpen && projectState.activeJobId);
    if (!keepJobLog && stagesRow) {
        stagesRow.innerHTML = '<div class="empty-state"><div class="emoji">⏳</div><p>加载中...</p></div>';
    }

    try {
        const data = await api(`/projects/${projectState.currentProjectId}/requirements/${reqId}/pipeline`);
        projectState.currentPipelineData = data;
        const req = data.requirement;

        // 更新标题栏
        document.getElementById('pipelineReqTitle').textContent = req.title;
        const statusEl = document.getElementById('pipelineReqStatus');
        statusEl.textContent = getStatusLabel(req.status);
        statusEl.className = `req-status ${req.status}`;

        // 更新执行信息栏
        renderPipelineInfoBar(data);

        // 渲染 Stage
        renderPipelineStages(stagesRow, data.stages);

        if (keepJobLog && projectState.activeJobId) {
            document.querySelectorAll('.pl-job-card').forEach(el => el.classList.remove('active'));
            document.querySelector(`.pl-job-card[data-job-id="${CSS.escape(projectState.activeJobId)}"]`)?.classList.add('active');
            let stageKey = '';
            for (const stage of (data.stages || [])) {
                if ((stage.jobs || []).some(j => j.id === projectState.activeJobId)) {
                    stageKey = stage.key;
                    break;
                }
            }
            await loadJobLogs(projectState.activeJobId, stageKey);
        } else {
            closeJobLogPanel();
        }
        _ensurePipelineProgressPoll();
    } catch (e) {
        stagesRow.innerHTML = `<div class="empty-state"><div class="emoji">❌</div><p>加载失败: ${escHtml(e.message)}</p></div>`;
    }
}

let _pipelineProgressTimer = null;
function _ensurePipelineProgressPoll() {
    if (_pipelineProgressTimer) return;
    _pipelineProgressTimer = setInterval(() => {
        const st = projectState.currentPipelineData?.requirement?.status;
        if (!projectState.currentPipelineReqId || (st !== 'analyzing' && st !== 'in_progress')) return;
        loadPipeline(projectState.currentPipelineReqId, { keepJobLog: true });
    }, 8000);
}

function formatDuration(seconds) {
    if (seconds == null || seconds < 0) return '-';
    if (seconds < 60) return `00:${String(seconds).padStart(2,'0')}`;
    const m = Math.floor(seconds / 60);
    const s = seconds % 60;
    if (m < 60) return `${String(m).padStart(2,'0')}:${String(s).padStart(2,'0')}`;
    const h = Math.floor(m / 60);
    const rm = m % 60;
    return `${String(h).padStart(2,'0')}:${String(rm).padStart(2,'0')}:${String(s).padStart(2,'0')}`;
}

function renderPipelineInfoBar(data) {
    // 执行状态 badge
    const statusMap = {
        success: { text: '执行成功', cls: 'success' },
        running: { text: '执行中', cls: 'running' },
        pending: { text: '等待执行', cls: 'pending' },
        paused: { text: '已暂停', cls: 'paused' },
        cancelled: { text: '已取消', cls: 'cancelled' },
        failed: { text: '执行失败', cls: 'failed' },
    };
    const st = statusMap[data.exec_status] || statusMap.pending;
    document.getElementById('pipelineExecStatus').innerHTML = `<span class="exec-badge ${st.cls}">${st.text}</span>`;

    // 时间线
    document.getElementById('plTriggerTime').textContent = data.trigger_time ? formatDateTime(data.trigger_time) : '-';
    document.getElementById('plStartTime').textContent = data.start_time ? formatDateTime(data.start_time) : '-';
    document.getElementById('plEndTime').textContent = data.end_time ? formatDateTime(data.end_time) : '-';

    // 总耗时
    document.getElementById('pipelineDuration').innerHTML = `总耗时: <strong>${formatDuration(data.total_duration)}</strong>`;
}

function renderPipelineStages(container, stages) {
    const controls = createRenderActions();
    const expandJobs = document.getElementById('plExpandJobs')?.checked ?? true;
    let html = '';

    stages.forEach((stage, idx) => {
        const cls = stage.status || 'pending';
        let statusText = '';
        if (cls === 'done') statusText = '✓ 已完成';
        else if (cls === 'running') statusText = '● 进行中';
        else if (cls === 'failed') statusText = '✗ 失败';
        else statusText = '○ 等待中';

        // Stage 圆点图标
        let dotContent = stage.icon;
        if (cls === 'done') dotContent = '✓';
        if (cls === 'failed') dotContent = '✗';

        // 警告/错误徽章（叠加在圆点右上角）
        const stageBadge = stage.has_error ? '<span class="pl-stage-badge error" title="存在失败/被拒绝的工单">✗</span>'
                         : stage.has_warning ? '<span class="pl-stage-badge warning" title="存在测试警告">⚠</span>'
                         : '';

        html += `<div class="pl-stage ${cls}">
            <div class="pl-stage-header">
                <div class="pl-stage-dot-wrap">
                    <div class="pl-stage-dot">${dotContent}</div>${stageBadge}
                </div>
                <div class="pl-stage-label">
                    <div class="pl-stage-name">${escHtml(stage.name)}</div>
                    <div class="pl-stage-status-text">${statusText}</div>
                </div>
            </div>
            <div class="pl-stage-jobs">`;

        // 渲染 Jobs
        const jobs = stage.jobs || [];
        if (jobs.length === 0 && cls !== 'pending') {
            html += `<div style="font-size:12px; color:var(--text-muted); padding:8px 0;">暂无任务</div>`;
        }

        jobs.forEach((job) => {
            const jobCls = job.status || 'pending';
            const jobIcon = jobCls === 'done' ? '✓' : (jobCls === 'running' ? '●' : (jobCls === 'failed' ? '✗' : '○'));
            const isActive = projectState.activeJobId === job.id;
            const dur = formatDuration(job.duration);
            // 警告/错误徽章
            const jobBadge = job.has_error ? '<span class="pl-job-badge error" title="存在失败/被拒绝的工单">✗</span>'
                           : job.has_warning ? '<span class="pl-job-badge warning" title="存在测试警告">⚠</span>'
                           : '';

            html += `<div class="pl-job-card ${isActive ? 'active' : ''} ${jobCls === 'pending' ? 'job-pending' : ''}" data-job-id="${escapeHtml(job.id)}" ${controls.click(() => selectJob(job.id, stage.key))}>
                <div class="pl-job-header">
                    <span class="pl-job-status-wrap"><span class="pl-job-status-icon ${jobCls}">${jobIcon}</span>${jobBadge}</span>
                    <span class="pl-job-name">${escHtml(job.title)}</span>
                    <span class="pl-job-duration">${dur}</span>
                    <span class="pl-job-expand ${expandJobs ? 'open' : ''}" ${controls.click((event, node) => { event.stopPropagation(); toggleJobExpand(node); })}>▾</span>
                </div>
                <div class="pl-job-subtasks ${expandJobs ? 'expanded' : ''}">`;

            // 子任务
            const subtasks = job.subtasks || [];
            subtasks.forEach(st => {
                const stIcon = st.status === 'completed' ? '✓' : (st.status === 'in_progress' ? '●' : '○');
                const stDur = formatDuration(st.duration);
                const stBadge = st.has_error ? ' <span class="pl-st-badge error" title="失败/被拒绝">✗</span>'
                              : st.has_warning ? ' <span class="pl-st-badge warning" title="测试有警告">⚠</span>'
                              : '';
                html += `<div class="pl-subtask-item">
                    <span class="pl-subtask-icon ${st.status}">${stIcon}</span>
                    <span class="pl-subtask-name">${escHtml(st.title)}${stBadge}</span>
                    <span class="pl-subtask-duration">${stDur}</span>
                </div>`;
            });

            html += `</div></div>`; // close pl-job-subtasks, pl-job-card
        });

        html += `</div></div>`; // close pl-stage-jobs, pl-stage
    });

    controls.mount(container, html);
}

function toggleExpandJobs() {
    const expanded = document.getElementById('plExpandJobs')?.checked ?? true;
    document.querySelectorAll('.pl-job-subtasks').forEach(el => {
        el.classList.toggle('expanded', expanded);
    });
    document.querySelectorAll('.pl-job-expand').forEach(el => {
        el.classList.toggle('open', expanded);
    });
}

function toggleJobExpand(arrow) {
    const card = arrow.closest('.pl-job-card');
    const subtasks = card?.querySelector('.pl-job-subtasks');
    if (subtasks) {
        subtasks.classList.toggle('expanded');
        arrow.classList.toggle('open');
    }
}

async function selectJob(jobId, stageKey) {
    projectState.activeJobId = jobId;
    // 高亮当前 Job 卡片
    document.querySelectorAll('.pl-job-card').forEach(el => el.classList.remove('active'));
    const card = document.querySelector(`.pl-job-card[data-job-id="${CSS.escape(jobId)}"]`);
    if (card) card.classList.add('active');

    // 打开日志抽屉
    const panel = document.getElementById('pipelineJobLogPanel');
    const overlay = document.getElementById('jobDrawerOverlay');
    panel.classList.add('active');
    overlay.classList.add('active');

    // 查找 Job 数据
    let job = null;
    if (projectState.currentPipelineData) {
        for (const stage of projectState.currentPipelineData.stages) {
            for (const j of (stage.jobs || [])) {
                if (j.id === jobId) { job = j; break; }
            }
            if (job) break;
        }
    }

    const titleEl = document.getElementById('jobLogTitle');
    const iconEl = document.getElementById('jobLogIcon');
    titleEl.textContent = job ? job.title : 'Job';

    if (job) {
        const cls = job.status || 'pending';
        iconEl.textContent = cls === 'done' ? '✓' : (cls === 'running' ? '●' : (cls === 'failed' ? '✗' : '○'));
        iconEl.style.background = cls === 'done' ? 'var(--success)' : (cls === 'running' ? 'var(--info)' : (cls === 'failed' ? 'var(--error)' : 'var(--text-muted)'));
    }

    // 加载日志
    await loadJobLogs(jobId, stageKey);
}

async function loadJobLogs(jobId, stageKey) {
    const entries = document.getElementById('jobLogEntries');
    entries.innerHTML = '<div class="log-panel-empty">加载日志...</div>';

    // 从 Job 数据中查找真正的 ticket_id
    let ticketId = null;
    let job = null;
    if (projectState.currentPipelineData) {
        for (const stage of projectState.currentPipelineData.stages) {
            for (const j of (stage.jobs || [])) {
                if (j.id === jobId) { job = j; ticketId = j.ticket_id; break; }
            }
            if (job) break;
        }
    }

    try {
        // 如果是需求分析阶段的 Job，从需求日志获取
        let logs = [];
        if (stageKey === 'requirement_analysis' && projectState.currentPipelineData) {
            // 从 pipeline data 中的 logs 字段过滤
            logs = (projectState.currentPipelineData.logs || []).filter(l => l.agent_type === 'ProductAgent' || l.agent_type === 'System');
            logs = logs.reverse(); // 按时间正序
        } else if (ticketId) {
            // 用真正的 ticket_id 获取日志
            const data = await api(`/tickets/${ticketId}/logs`);
            logs = (data.logs || []).reverse();
        } else if (projectState.currentPipelineData) {
            // 多工单阶段（ticket_id 为 null），从 pipeline 全量日志按 Agent 类型过滤
            const stageAgentMap = {
                architecture: 'ArchitectAgent',
                development: 'DevAgent',
                testing: 'TestAgent',
                deployment: 'DeployAgent',
            };
            const targetAgent = stageAgentMap[stageKey];
            logs = (projectState.currentPipelineData.logs || []).filter(l =>
                !targetAgent || l.agent_type === targetAgent || l.agent_type === 'Orchestrator'
            );
            logs = logs.reverse();
        } else {
            // 预期 Job（还没执行），无日志
            entries.innerHTML = '<div class="log-panel-empty">该任务尚未执行，暂无日志</div>';
            return;
        }

        if (logs.length === 0) {
            entries.innerHTML = '<div class="log-panel-empty">暂无日志</div>';
            return;
        }

        let html = '';
        logs.forEach((log, i) => {
            let message = '';
            try {
                const parsed = JSON.parse(log.detail || '{}');
                message = parsed.message || '';
            } catch { message = log.detail || ''; }

            const level = log.level || 'info';
            const agent = log.agent_type || 'System';
            const action = log.action || '';
            const time = formatTime(log.created_at) || '';

            // 格式化日志行（类似蓝盾输出格式）
            let prefix = '';
            if (log.from_status && log.to_status) {
                prefix = `[${getStatusLabel(log.from_status)} → ${getStatusLabel(log.to_status)}] `;
            }

            const text = `${time} [${agent}] ${action ? action + ': ' : ''}${prefix}${message}`;
            const textCls = level === 'error' ? 'error' : (level === 'warn' ? 'warn' : 'info');

            html += `<div class="job-log-line">
                <span class="job-log-line-num">${i + 1}</span>
                <span class="job-log-line-text ${textCls}">${escHtml(text)}</span>
            </div>`;
        });

        entries.innerHTML = html;
        // 滚动到底部
        const body = document.getElementById('jobLogBody');
        if (body) body.scrollTop = body.scrollHeight;
    } catch (e) {
        entries.innerHTML = `<div class="log-panel-empty">加载失败: ${escHtml(e.message)}</div>`;
    }
}

function closeJobLogPanel() {
    projectState.activeJobId = null;
    const panel = document.getElementById('pipelineJobLogPanel');
    const overlay = document.getElementById('jobDrawerOverlay');
    if (panel) panel.classList.remove('active');
    if (overlay) overlay.classList.remove('active');
    document.querySelectorAll('.pl-job-card').forEach(el => el.classList.remove('active'));
}

function switchJobLogTab(tab) {
    document.querySelectorAll('.job-log-tab').forEach(el => el.classList.remove('active'));
    event.target.classList.add('active');
    const entries = document.getElementById('jobLogEntries');

    if (tab === 'ai') {
        loadJobLLMLogs();
    } else if (tab === 'artifacts') {
        loadJobArtifacts();
    } else if (tab === 'commands') {
        loadJobCommands();
    } else if (projectState.activeJobId) {
        // 重新加载日志
        let stageKey = '';
        if (projectState.currentPipelineData) {
            for (const stage of projectState.currentPipelineData.stages) {
                if ((stage.jobs || []).some(j => j.id === projectState.activeJobId)) {
                    stageKey = stage.key;
                    break;
                }
            }
        }
        loadJobLogs(projectState.activeJobId, stageKey);
    }
}

async function loadJobLLMLogs() {
    const controls = createRenderActions();
    const entries = document.getElementById('jobLogEntries');
    entries.innerHTML = '<div class="log-panel-empty">加载 AI 对话记录...</div>';

    // 查找当前 Job 的 ticket_id 和所属阶段
    let ticketId = null;
    let reqId = null;
    let stageKey = null;
    if (projectState.currentPipelineData) {
        reqId = projectState.currentPipelineData.requirement?.id;
        for (const stage of projectState.currentPipelineData.stages) {
            for (const j of (stage.jobs || [])) {
                if (j.id === projectState.activeJobId) {
                    ticketId = j.ticket_id;
                    stageKey = stage.key;
                    break;
                }
            }
            if (stageKey) break;
        }
    }

    try {
        let conversations = [];
        if (stageKey === 'requirement_analysis' && reqId) {
            const data = await api(`/requirements/${reqId}/llm-logs`);
            conversations = data.conversations || [];
        } else if (ticketId) {
            const data = await api(`/tickets/${ticketId}/llm-logs`);
            conversations = data.conversations || [];
        } else if (reqId) {
            // 多工单阶段（ticket_id 为 null），按需求 ID 查询所有 LLM 日志
            const data = await api(`/requirements/${reqId}/llm-logs`);
            // 按阶段对应的 Agent 类型过滤
            const stageAgentMap = {
                architecture: 'ArchitectAgent',
                development: 'DevAgent',
                testing: 'TestAgent',
                deployment: 'DeployAgent',
            };
            const targetAgent = stageAgentMap[stageKey];
            conversations = (data.conversations || []).filter(c =>
                !targetAgent || c.agent_type === targetAgent
            );
        }

        if (conversations.length === 0) {
            entries.innerHTML = '<div class="log-panel-empty">暂无 AI 对话记录</div>';
            return;
        }

        let html = '';
        conversations.forEach((conv, i) => {
            const time = formatTime(conv.created_at) || '';
            const agent = conv.agent_type || 'System';
            const action = conv.action || '';
            const model = conv.model || '-';
            const inputTokens = conv.input_tokens || '-';
            const outputTokens = conv.output_tokens || '-';
            const duration = conv.duration_ms ? (conv.duration_ms / 1000).toFixed(1) + 's' : '-';
            const status = conv.status || 'success';
            const statusIcon = status === 'success' ? '✅' : (status === 'fallback' ? '⚠️' : '❌');

            // 解析 messages
            let messagesHtml = '';
            try {
                const msgs = JSON.parse(conv.messages || '[]');
                msgs.forEach(msg => {
                    const role = msg.role || 'user';
                    const roleLabel = role === 'system' ? '🔧 System' : (role === 'user' ? '👤 User' : '🤖 Assistant');
                    const roleClass = role === 'system' ? 'system' : (role === 'user' ? 'user' : 'assistant');
                    // 截断太长的 content
                    let content = msg.content || '';
                    const truncated = content.length > 2000;
                    if (truncated) content = content.slice(0, 2000);
                    messagesHtml += `<div class="llm-msg ${roleClass}">
                        <div class="llm-msg-role">${roleLabel}</div>
                        <pre class="llm-msg-content">${escHtml(content)}${truncated ? '\n... (已截断)' : ''}</pre>
                    </div>`;
                });
            } catch { messagesHtml = '<div class="llm-msg">无法解析消息</div>'; }

            // Response
            let responseText = conv.response || '';
            const resTruncated = responseText.length > 3000;
            if (resTruncated) responseText = responseText.slice(0, 3000);

            html += `<div class="llm-conv-card" ${controls.click((_event, node) => toggleLLMConvDetail(node))}>
                <div class="llm-conv-header">
                    <span class="llm-conv-num">#${conversations.length - i}</span>
                    <span class="llm-conv-agent">${escHtml(agent)}</span>
                    <span class="llm-conv-action">${escHtml(action)}</span>
                    <span class="llm-conv-meta">${statusIcon} ${escHtml(model)} | 输入 ${inputTokens} tokens | 输出 ${outputTokens} tokens | ${duration}</span>
                    <span class="llm-conv-time">${time}</span>
                </div>
                <div class="llm-conv-detail" style="display:none;">
                    <div class="llm-conv-section">
                        <h5>📤 Prompt Messages</h5>
                        ${messagesHtml}
                    </div>
                    <div class="llm-conv-section">
                        <h5>📥 LLM Response</h5>
                        <pre class="llm-response-content">${escHtml(responseText)}${resTruncated ? '\n... (已截断)' : ''}</pre>
                    </div>
                </div>
            </div>`;
        });

        controls.mount(entries, html);
    } catch (e) {
        entries.innerHTML = `<div class="log-panel-empty">加载失败: ${escHtml(e.message)}</div>`;
    }
}

function toggleLLMConvDetail(el) {
    const detail = el.querySelector('.llm-conv-detail');
    if (detail) {
        detail.style.display = detail.style.display === 'none' ? 'block' : 'none';
    }
}

async function loadJobArtifacts() {
    const controls = createRenderActions();
    const entries = document.getElementById('jobLogEntries');
    entries.innerHTML = '<div class="log-panel-empty">加载产出文件...</div>';

    // 查找当前 Job 的 ticket_id
    let ticketId = null;
    let reqId = null;
    let stageKey = null;
    if (projectState.currentPipelineData) {
        reqId = projectState.currentPipelineData.requirement?.id;
        for (const stage of projectState.currentPipelineData.stages) {
            for (const j of (stage.jobs || [])) {
                if (j.id === projectState.activeJobId) {
                    ticketId = j.ticket_id;
                    stageKey = stage.key;
                    break;
                }
            }
            if (stageKey) break;
        }
    }

    try {
        let artifacts = [];
        if (stageKey === 'requirement_analysis' && reqId) {
            // 需求分析阶段：获取需求级产物
            const data = await api(`/requirements/${reqId}/artifacts`);
            artifacts = (data.artifacts || []).filter(a => !a.ticket_id);
        } else if (ticketId) {
            const data = await api(`/tickets/${ticketId}/artifacts`);
            artifacts = data.artifacts || [];
        } else if (reqId) {
            // 多工单阶段（ticket_id 为 null），按需求 ID 查询所有产出文件
            const data = await api(`/requirements/${reqId}/artifacts`);
            // 按阶段对应的产物类型过滤
            const stageArtifactTypes = {
                architecture: ['architecture'],
                development: ['code'],
                testing: ['test'],
                deployment: ['deploy_config'],
            };
            const targetTypes = stageArtifactTypes[stageKey] || [];
            artifacts = (data.artifacts || []).filter(a =>
                targetTypes.length === 0 || targetTypes.includes(a.type)
            );
        }

        // 对于 deploy_config 类型只保留最新一条（避免重复部署产生多张卡片）
        const _seenTypes = new Set();
        const _dedupTypes = new Set(['deploy_config']);
        artifacts = [...artifacts].reverse().filter(a => {
            if (_dedupTypes.has(a.type)) {
                if (_seenTypes.has(a.type)) return false;
                _seenTypes.add(a.type);
            }
            return true;
        }).reverse();

        if (artifacts.length === 0) {
            entries.innerHTML = '<div class="log-panel-empty">暂无产出文件</div>';
            return;
        }

        let html = '';
        artifacts.forEach(a => {
            const icon = getArtifactIcon(a.type);
            const time = formatDateTime(a.created_at);

            // 解析文件列表（从 content 中提取）
            let filesHtml = '';
            let contentPreview = '';
            try {
                const parsed = JSON.parse(a.content || '{}');
                // 提取代码文件列表
                if (parsed.files && Array.isArray(parsed.files)) {
                    filesHtml = '<div class="artifact-files"><h6>📁 文件列表</h6>';
                    parsed.files.forEach(f => {
                        const fileName = typeof f === 'string' ? f : (f.path || f.name || f.filename || JSON.stringify(f));
                        const lang = typeof f === 'object' ? (f.language || '') : '';
                        filesHtml += `<div class="artifact-file-item">
                            <span class="file-icon">📄</span>
                            <span class="file-name">${escHtml(fileName)}</span>
                            ${lang ? `<span class="file-lang">${escHtml(lang)}</span>` : ''}
                        </div>`;
                    });
                    filesHtml += '</div>';
                }
                contentPreview = JSON.stringify(parsed, null, 2);
            } catch {
                contentPreview = a.content || '';
            }

            // 截断过长内容
            const truncated = contentPreview.length > 5000;
            if (truncated) contentPreview = contentPreview.slice(0, 5000);

            html += `<div class="artifact-card" ${controls.click((_event, node) => toggleArtifactExpand(node))}>
                <div class="artifact-header">
                    <span class="artifact-icon">${icon}</span>
                    <span class="artifact-name">${escHtml(a.name || a.type)}</span>
                    <span class="artifact-type tag tag-module">${escHtml(a.type)}</span>
                    <span class="artifact-time">${time}</span>
                </div>
                ${filesHtml}
                <div class="artifact-content-expand" style="display:none;">
                    <pre class="artifact-raw-content">${escHtml(contentPreview)}${truncated ? '\n... (已截断)' : ''}</pre>
                </div>
            </div>`;
        });

        controls.mount(entries, html);
    } catch (e) {
        entries.innerHTML = `<div class="log-panel-empty">加载失败: ${escHtml(e.message)}</div>`;
    }
}

function toggleArtifactExpand(el) {
    const content = el.querySelector('.artifact-content-expand');
    if (content) {
        content.style.display = content.style.display === 'none' ? 'block' : 'none';
    }
}

function scrollToPipelineLogs() {
    const panel = document.getElementById('pipelineJobLogPanel');
    const overlay = document.getElementById('jobDrawerOverlay');
    if (panel) {
        panel.classList.add('active');
        overlay.classList.add('active');
    }
}

async function showRequirementDetail(reqId) {
    const controls = createRenderActions();
    const pid = projectState.currentProjectId;
    try {
        const data = await api(`/projects/${pid}/requirements/${reqId}`);
        if (projectState.currentProjectId !== pid) return;
        // 打开抽屉显示需求详情
        const drawerTitle = document.getElementById('drawerTitle');
        const drawerBody = document.getElementById('drawerBody');

        drawerTitle.textContent = `📋 ${data.title}`;

        let html = `
        <div class="drawer-section">
            <h4>需求信息</h4>
            <button type="button" class="btn btn-sm canvas-locate-btn" ${controls.click(() => {
                if (projectState.currentProjectId !== pid) return;
                closeDrawer({persistRight: false});
                switchTab('canvas', {pid,req:reqId});
            })}>定位到画布</button>
            <div class="detail-grid">
                <span class="detail-label">状态</span>
                <span class="detail-value"><span class="req-status ${data.status}">${getStatusLabel(data.status)}</span></span>
                <span class="detail-label">优先级</span>
                <span class="detail-value">${escHtml(data.priority)}</span>
                <span class="detail-label">提交时间</span>
                <span class="detail-value">${formatDateTime(data.created_at)}</span>
                <span class="detail-label">开发分支</span>
                <span class="detail-value">${data.branch_name ? `<span class="req-branch-tag">🌿 ${escHtml(data.branch_name)}</span>` : '<span style="color:var(--text-muted);">未创建</span>'}</span>
            </div>
        </div>
        <div class="drawer-section">
            <h4>描述</h4>
            <p style="font-size:13px; color:var(--text-secondary); line-height:1.7;">${escHtml(data.description)}</p>
        </div>`;

        // PRD
        if (data.prd_content) {
            html += `
            <div class="drawer-section">
                <h4>PRD 摘要</h4>
                <p style="font-size:13px; color:var(--text-secondary); line-height:1.7; background:var(--bg-elevated); padding:12px; border-radius:var(--radius-sm);">${escHtml(data.prd_content)}</p>
            </div>`;
        }

        // 完成报告
        if (data.status === 'completed') {
            html += `
            <div class="drawer-section">
                <h4>📊 完成报告</h4>
                <div id="reqReportContent-${data.id}" style="font-size:12px; color:var(--text-muted); padding:8px;">加载中...</div>
            </div>`;
            // 异步加载报告
            setTimeout(() => loadRequirementReport(data.id), 100);
        }

        // 操作按钮
        let reqActions = '';
        if (data.status === 'submitted') {
            reqActions += `<button class="btn btn-primary btn-sm" ${controls.click(() => decomposeReq(data.id))}>🤖 AI 拆单</button>`;
            reqActions += `<button class="btn btn-sm" style="color:var(--error); margin-left:8px;" ${controls.click(() => cancelReq(data.id))}>✗ 取消</button>`;
        }
        if (data.status === 'completed' || data.status === 'decomposed' || data.status === 'in_progress') {
            reqActions += `<button class="btn btn-sm btn-primary" ${controls.click(() => rerunReq(data.id))}>🔄 重新执行</button>`;
        }
        reqActions += `<button class="btn btn-sm" style="color:var(--error); margin-left:8px;" ${controls.click(() => deleteReq(data.id, data.title))}>🗑️ 删除</button>`;
        html += `
            <div class="drawer-section">
                <h4>操作</h4>
                <div style="display:flex; gap:8px; flex-wrap:wrap;">${reqActions}</div>
            </div>`;

        // 关联工单
        const tickets = data.tickets || [];
        if (tickets.length > 0) {
            html += `
            <div class="drawer-section">
                <h4>关联工单 (${tickets.length})</h4>
                ${tickets.map(t => `
                    <div style="background:var(--bg-elevated); padding:10px; border-radius:var(--radius-sm); margin-bottom:6px; cursor:pointer; display:flex; justify-content:space-between; align-items:center;" ${controls.click(() => openTicketDrawer(t.id))}>
                        <span style="font-size:13px;">${escHtml(t.title)}</span>
                        <span class="tag tag-module" style="font-size:11px;">${getStatusLabel(t.status)}</span>
                    </div>
                `).join('')}
            </div>`;
        }

        controls.mount(drawerBody, html);
        document.getElementById('drawerOverlay').classList.toggle('active', !adsShell.isProjectShell());
        document.getElementById('ticketDrawer').classList.add('active');
        if (adsShell.isProjectShell()) adsShell.openRight({tab:'ticket', split:false});
    } catch (e) {
        showToast(`加载需求详情失败: ${e.message}`, 'error');
    }
}

async function loadRequirementReport(reqId) {
    const container = document.getElementById(`reqReportContent-${reqId}`);
    if (!container) return;
    try {
        const data = await api(`/projects/${projectState.currentProjectId}/requirements/${reqId}/artifacts`);
        const report = (data.artifacts || []).find(a => a.type === 'report');
        if (report && report.content) {
            // 简单的 Markdown 渲染（表格、标题、列表）
            let html = report.content
                .replace(/^### (.*$)/gm, '<h5 style="margin:8px 0 4px;">$1</h5>')
                .replace(/^## (.*$)/gm, '<h4 style="margin:12px 0 6px; color:var(--text-primary);">$1</h4>')
                .replace(/^# (.*$)/gm, '<h3 style="margin:16px 0 8px; color:var(--text-primary);">$1</h3>')
                .replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>')
                .replace(/`(.*?)`/g, '<code style="background:var(--bg-hover); padding:1px 4px; border-radius:3px; font-size:11px;">$1</code>')
                .replace(/^- (.*$)/gm, '<div style="padding-left:12px;">• $1</div>')
                .replace(/\n/g, '<br>');
            container.innerHTML = `<div style="max-height:400px; overflow-y:auto; font-size:12px; line-height:1.7; color:var(--text-secondary);">${html}</div>`;
        } else {
            container.innerHTML = '<span style="color:var(--text-muted);">暂无报告（需求完成后自动生成）</span>';
        }
    } catch (e) {
        container.innerHTML = `<span style="color:var(--error);">加载失败: ${escHtml(e.message)}</span>`;
    }
}

async function decomposeReq(reqId) {
    try {
        showToast('正在 AI 拆单...', 'info');
        await api(`/projects/${projectState.currentProjectId}/requirements/${reqId}/decompose`, { method: 'POST' });
        showToast('拆单已启动', 'success');
        closeDrawer();
        setTimeout(() => {
            refreshBoard();
            loadRequirements();
            loadRequirementFilter();
        }, 2000);
    } catch (e) {
        showToast(`拆单失败: ${e.message}`, 'error');
    }
}

async function cancelReq(reqId) {
    if (!confirm('确定取消此需求？')) return;
    try {
        await api(`/projects/${projectState.currentProjectId}/requirements/${reqId}`, { method: 'DELETE' });
        showToast('需求已取消', 'info');
        closeDrawer();
        loadRequirements();
    } catch (e) {
        showToast(`取消失败: ${e.message}`, 'error');
    }
}

async function rerunReq(reqId) {
    if (!confirm('确定重新执行此需求？\n\n所有关联工单将重置为待启动状态，重新走开发流程。')) return;
    try {
        await api(`/projects/${projectState.currentProjectId}/requirements/${reqId}/rerun`, { method: 'POST' });
        showToast('需求已重置，工单将重新执行', 'success');
        closeDrawer();
        loadRequirements();
        refreshBoard();
    } catch (e) {
        showToast(`重新执行失败: ${e.message}`, 'error');
    }
}

async function deleteReq(reqId, title) {
    if (!confirm(`确定永久删除需求「${title}」？\n\n此操作将同时删除所有关联工单、日志和产出文件，且不可恢复！`)) return;
    try {
        await api(`/projects/${projectState.currentProjectId}/requirements/${reqId}/permanent`, { method: 'DELETE' });
        showToast(`需求「${title}」已永久删除`, 'success');
        closeDrawer();
        loadRequirements();
        loadRequirementFilter();
        refreshBoard();
    } catch (e) {
        showToast(`删除失败: ${e.message}`, 'error');
    }
}

// ==================== Agent 监控面板 ====================

let agentMonitorTimer = null;

function startAgentMonitor() {
    loadAgentMonitor();
    if (agentMonitorTimer) clearInterval(agentMonitorTimer);
    agentMonitorTimer = setInterval(loadAgentMonitor, 5000);
}

function stopAgentMonitor() {
    if (agentMonitorTimer) { clearInterval(agentMonitorTimer); agentMonitorTimer = null; }
}

async function loadAgentMonitor() {
    const controls = createRenderActions();
    const grid = document.getElementById('agentMonitorGrid');
    if (!grid) return;

    try {
        const [data, orchData] = await Promise.all([
            requestRaw(`${API}/agents/status`).then(r => r.json()),
            requestRaw(`${API}/agents/orchestrator`).then(r => r.json()).catch(() => null),
        ]);
        const agents = data.agents || {};
        const processingCount = data.processing_count || 0;

        const agentIcons = {
            'ProductAgent': '📋',
            'ArchitectAgent': '🏗️',
            'DevAgent': '💻',
            'TestAgent': '🧪',
            'ReviewAgent': '🔍',
            'DeployAgent': '🚀',
        };

        const agentRoles = {
            'ProductAgent': '产品验收',
            'ArchitectAgent': '架构设计',
            'DevAgent': '代码开发',
            'TestAgent': '测试执行',
            'ReviewAgent': '代码审查',
            'DeployAgent': '部署发布',
        };

        // ── Orchestrator 调度状态块 ──
        let orchHtml = '';
        if (orchData) {
            const maxC = orchData.max_concurrent || 2;
            const usedC = orchData.processing_count || 0;
            const slotBar = '█'.repeat(usedC) + '░'.repeat(Math.max(0, maxC - usedC));
            const slotColor = usedC >= maxC ? 'var(--warning)' : 'var(--success)';
            const activeAgents = orchData.active_agents || [];
            const qSummary = orchData.queue_summary || {};
            const qCount = orchData.queue_count || 0;
            const qPreview = orchData.queue_preview || [];

            const activeRows = activeAgents.length > 0
                ? activeAgents.map(a => {
                    const tid = (a.ticket_id || '').slice(-8);
                    const elapsed = a.elapsed_s > 60
                        ? `${Math.floor(a.elapsed_s/60)}m${a.elapsed_s%60}s`
                        : `${a.elapsed_s}s`;
                    const tidLink = a.ticket_id
                        ? `<a class="log-ticket-link" ${controls.click(event => { event.stopPropagation(); _openTicketByShortId(tid); })} title="打开工单">${escHtml(tid)}</a>`
                        : '-';
                    return `<div class="orch-active-row">
                        <span class="orch-agent-badge">${escHtml(a.agent)}</span>
                        <span class="orch-action">${escHtml(a.action)}</span>
                        <span class="orch-ticket">${tidLink}</span>
                        <span class="orch-elapsed" style="color:${a.elapsed_s > 300 ? 'var(--warning)' : 'var(--text-muted)'}">${elapsed}</span>
                    </div>`;
                }).join('')
                : '<div style="color:var(--text-muted);font-size:12px;padding:4px 0;">当前无 Agent 运行</div>';

            const qSummaryTags = Object.entries(qSummary).map(([s, n]) =>
                `<span class="orch-queue-tag">${escHtml(s)}×${n}</span>`
            ).join('');

            orchHtml = `
            <div class="orch-panel">
                <div class="orch-panel-header">
                    <span class="orch-title">⚙️ Orchestrator 调度引擎</span>
                    <span class="orch-slot" style="color:${slotColor}">
                        并发槽位 ${slotBar} ${usedC}/${maxC}
                    </span>
                </div>
                <div class="orch-section-label">▶ 正在执行（${activeAgents.length}）</div>
                <div class="orch-active-list">${activeRows}</div>
                ${qCount > 0 ? `
                <div class="orch-section-label">⏳ 待处理队列（${qCount}）</div>
                <div class="orch-queue-tags">${qSummaryTags}</div>
                ${qPreview.length > 0 ? `<div class="orch-queue-preview">${
                    qPreview.map(t => `<div class="orch-queue-item">
                        <span class="orch-queue-status">${escHtml(t.status)}</span>
                        <span class="orch-queue-title">${escHtml((t.title||'').slice(0,40))}</span>
                    </div>`).join('')
                }</div>` : ''}` : '<div style="color:var(--text-muted);font-size:11px;padding:4px 0;">队列为空</div>'}
            </div>`;
        }

        let html = orchHtml + `<div style="display:flex; gap:8px; margin:12px 0 16px; flex-wrap:wrap;">
            <div class="agent-summary-card">
                <span style="font-size:20px;">⚡</span>
                <span>处理中: <strong>${processingCount}</strong></span>
            </div>
        </div>`;

        html += '<div class="agent-monitor-grid">';
        for (const [name, info] of Object.entries(agents)) {
            const icon = agentIcons[name] || '🤖';
            const role = agentRoles[name] || name;
            const isWorking = info.status === 'working';
            const statusClass = isWorking ? 'agent-working' : 'agent-idle';
            const statusText = isWorking ? '工作中' : '空闲';
            const completed = info.completed_count || 0;
            const errors = info.error_count || 0;

            let taskInfo = '';
            if (isWorking && info.ticket_title) {
                const elapsed = info.started_at ? Math.round((Date.now() - new Date(info.started_at).getTime()) / 1000) : 0;
                taskInfo = `
                    <div class="agent-task-info">
                        <div class="agent-task-title">${escHtml(info.ticket_title)}</div>
                        <div class="agent-task-action">${escHtml(info.action || '')} · ${elapsed}s</div>
                    </div>`;
            }

            // Action/Mode/Watch 信息
            const actions = info.actions || [];
            const reactMode = info.react_mode || 'single';
            const watchActions = info.watch_actions || [];
            const isActionMode = info.is_action_mode || false;

            const modeLabels = {single: '单步', by_order: '顺序', react: '自主'};
            const modeColors = {single: 'var(--text-muted)', by_order: 'var(--primary)', react: 'var(--success)'};

            let capabilityHtml = '';
            if (actions.length > 0) {
                capabilityHtml += `<div class="agent-capability-row"><span class="cap-label">Actions</span><span>${actions.map(a => '<code>' + escHtml(a) + '</code>').join(' ')}</span></div>`;
            }
            capabilityHtml += `<div class="agent-capability-row"><span class="cap-label">Mode</span><span style="color:${modeColors[reactMode] || 'inherit'};font-weight:500;">${modeLabels[reactMode] || reactMode}</span></div>`;
            if (watchActions.length > 0) {
                capabilityHtml += `<div class="agent-capability-row"><span class="cap-label">Watch</span><span>${watchActions.map(w => '<code>' + escHtml(w) + '</code>').join(' ')}</span></div>`;
            }

            html += `
                <div class="agent-card ${statusClass}">
                    <div class="agent-card-header">
                        <span class="agent-icon">${icon}</span>
                        <div>
                            <div class="agent-name">${name}</div>
                            <div class="agent-role">${role}</div>
                        </div>
                        <span class="agent-status-dot ${statusClass}"></span>
                    </div>
                    <div class="agent-status-text">${statusText}${isActionMode ? ' <span style="font-size:10px;color:var(--primary);">● ActionNode</span>' : ''}</div>
                    ${taskInfo}
                    <div class="agent-capability-section">${capabilityHtml}</div>
                    <div class="agent-stats-row">
                        <span>✅ 完成 ${completed}</span>
                        <span>❌ 异常 ${errors}</span>
                    </div>
                </div>`;
        }
        html += '</div>';

        controls.mount(grid, html);
    } catch (e) {
        grid.innerHTML = `<div class="empty-state"><p>加载失败: ${escHtml(e.message)}</p></div>`;
    }
}

// ==================== 统计面板 ====================

// ==================== 项目流程页 ====================

async function loadFlowPage(target) {
    const pid=projectState.currentProjectId, controls=createRenderActions();
    if (!pid || target?.pid && target.pid!==pid) return;
    const container = document.getElementById('flowContent');
    if (!container) return;
    container.innerHTML = '<div style="color:var(--text-muted);padding:20px;">加载中…</div>';

    try {
        const d = await api(`/projects/${pid}/flow`);
        if (projectState.currentProjectId!==pid || !document.getElementById('tab-flow')?.classList.contains('active')) return;
        const stages = d.stages || [];
        const selected=stages.find(s=>s.key===target?.flowKey || target?.stage && s.sop_stages?.includes(target.stage));
        const totalTickets = d.total_tickets || 0;
        const fragments = d.active_fragments || [];

        let html = `
        <div class="flow-summary">
            <div class="flow-kpi">
                <div class="eff-kpi-val">${d.total_requirements || 0}</div>
                <div class="eff-kpi-label">需求总数</div>
            </div>
            <div class="flow-kpi">
                <div class="eff-kpi-val">${totalTickets}</div>
                <div class="eff-kpi-label">工单总数</div>
            </div>
            <div class="flow-kpi" style="flex:2;min-width:200px;">
                <div style="font-size:11px;color:var(--text-muted);margin-bottom:4px;">激活 fragments</div>
                <div style="display:flex;flex-wrap:wrap;gap:4px;">
                    ${fragments.map(f => `<span class="req-branch-tag" style="font-size:10px;">${escHtml(f)}</span>`).join('') || '<span style="color:var(--text-muted);font-size:11px;">仅基础 SOP</span>'}
                </div>
            </div>
        </div>
        <div class="flow-stages-list">`;

        for (let i = 0; i < stages.length; i++) {
            const s = stages[i];
            const pct = totalTickets > 0 ? Math.round((s.ticket_count / totalTickets) * 100) : 0;
            const isLast = i === stages.length - 1;
            html += `
            <div class="flow-stage-row${s===selected?' canvas-located':''}">
                <div class="flow-stage-icon">${escHtml(s.icon || '⚙️')}</div>
                <div class="flow-stage-info">
                    <div class="flow-stage-name">${escHtml(s.name)}</div>
                    ${s.description ? `<div class="flow-stage-desc">${escHtml(s.description)}</div>` : ''}
                </div>
                <div class="flow-stage-bar-wrap">
                    <div class="flow-stage-bar">
                        <div class="flow-stage-bar-fill ${s.ticket_count > 0 ? 'active' : ''}"
                             style="width:${pct}%"></div>
                    </div>
                </div>
                <div class="flow-stage-count ${s.ticket_count > 0 ? 'has-tickets' : ''}">
                    ${s.ticket_count > 0 ? `<span>${s.ticket_count} 个工单</span>` : '<span style="color:var(--text-muted);">-</span>'}
                    <button type="button" class="pc-button" ${controls.click(() => {
                        if (projectState.currentProjectId===pid) switchTab('canvas', s===selected && target?.origin ? target.origin : {pid,flowKey:s.key});
                    })}>定位到画布</button>
                </div>
                ${!isLast ? '<div class="flow-stage-arrow">→</div>' : '<div class="flow-stage-arrow"></div>'}
            </div>`;
        }
        html += '</div>';

        // 底部说明
        html += `<div style="margin-top:16px;padding:10px 12px;background:var(--bg);border-radius:6px;font-size:11px;color:var(--text-muted);">
            💡 流程由 <strong>基础 SOP</strong>（设置 → 流程配置）+ 按项目 Traits 注入的 <strong>Fragment</strong> 组合而成。
            修改 Traits 后刷新此页即可看到最新流程。
        </div>`;

        controls.mount(container,html);
        if (selected) container.querySelector('.canvas-located')?.scrollIntoView({block:'nearest'});
        else if (target?.stage) showToast('现行项目流程未收录该工单阶段','warning');
    } catch (e) {
        container.innerHTML = `<div class="empty-state"><p>加载失败: ${escHtml(e.message)}</p></div>`;
    }
}

// ==================== 对话追踪（trace） ====================
// 「一次对话」= 一个 turn_id。这里把某个 session 里所有 turn 展开，
// 让你能看到「用户发这句话之后，AI 内部跑了哪些 LLM 调用（含 Compaction
// 那种嵌套调用）、执行了哪些工具」。数据来自 /api/chat/sessions/{id}/trace。
let _chatTraceSessions = [];
let _chatTraceCurrentSid = null;
let _chatTraceLastData = null;

async function loadChatTrace() {
    // 1. 拉 session 列表（当前项目；全局会话由 project_id=null 表示）
    const sel = document.getElementById('chatTraceSessionSel');
    const body = document.getElementById('chatTraceBody');
    if (!sel || !body) return;
    if (!projectState.currentProjectId) {
        body.innerHTML = '<div class="chat-trace-empty">请先进入一个项目。</div>';
        return;
    }
    body.innerHTML = '<div class="chat-trace-empty">加载会话列表…</div>';
    try {
        // 项目会话在 project-scoped 路由：/api/projects/{pid}/chat/sessions
        // （全局会话在 /api/chat/sessions，是另一条路由，两者互不含）
        const r = await requestRaw(`${API}/projects/${encodeURIComponent(projectState.currentProjectId)}/chat/sessions?project_id=${encodeURIComponent(projectState.currentProjectId)}&limit=100`);
        const d = await r.json();
        _chatTraceSessions = d.sessions || [];
    } catch (e) {
        body.innerHTML = `<div class="chat-trace-empty">加载会话失败：${escHtml(e.message)}</div>`;
        return;
    }
    if (!_chatTraceSessions.length) {
        sel.innerHTML = '<option value="">（暂无会话）</option>';
        body.innerHTML = '<div class="chat-trace-empty">这个项目还没有聊天会话。到右边的聊天面板发条消息就会有了。</div>';
        return;
    }
    sel.innerHTML = _chatTraceSessions.map(s => {
        const title = escHtml(s.title || '(无标题)');
        const cnt = s.message_count || 0;
        const when = (s.updated_at || '').slice(5, 16).replace('T', ' ');
        return `<option value="${escHtml(s.id)}">${title} · ${cnt} 条 · ${when}</option>`;
    }).join('');
    // 保持之前选中的 session，找不到就用第一个
    if (!_chatTraceCurrentSid || !_chatTraceSessions.some(s => s.id === _chatTraceCurrentSid)) {
        _chatTraceCurrentSid = _chatTraceSessions[0].id;
    }
    sel.value = _chatTraceCurrentSid;
    await loadChatTraceDetail();
}

async function loadChatTraceDetail() {
    const sel = document.getElementById('chatTraceSessionSel');
    const body = document.getElementById('chatTraceBody');
    const meta = document.getElementById('chatTraceMeta');
    if (!sel || !body) return;
    const sid = sel.value;
    if (!sid) return;
    _chatTraceCurrentSid = sid;
    body.innerHTML = '<div class="chat-trace-empty">加载对话轨迹…</div>';
    if (meta) meta.textContent = '';
    try {
        const url = `${API}/projects/${encodeURIComponent(projectState.currentProjectId)}/chat/sessions/${encodeURIComponent(sid)}/trace`;
        const r = await requestRaw(url);
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        _chatTraceLastData = await r.json();
    } catch (e) {
        body.innerHTML = `<div class="chat-trace-empty">加载失败：${escHtml(e.message)}</div>`;
        return;
    }
    renderChatTrace(_chatTraceLastData);
}

function renderChatTrace(data) {
    const body = document.getElementById('chatTraceBody');
    const meta = document.getElementById('chatTraceMeta');
    if (!body) return;
    _renderChatTraceInto(data, body, meta);
}

function _renderTraceTurn(turn, idx) {
    const started = (turn.started_at || '').slice(11, 19);
    const userMsg = (turn.messages || []).find(m => m.role === 'user');
    const asstMsg = (turn.messages || []).find(m => m.role === 'assistant');
    const preview = userMsg ? escHtml((userMsg.content || '').trim().slice(0, 80)) : '(无用户消息)';
    const llms = turn.llm_calls || [];
    const tools = turn.tool_calls || [];
    const end = turn.session_end;

    // 事件流：LLM / 工具 / SESSION_END 按 started_at 排序合并
    const events = [];
    llms.forEach(l => events.push({ kind: 'llm', ts: l.started_at || l.created_at, data: l }));
    tools.forEach(t => events.push({ kind: 'tool', ts: t.started_at || t.created_at, data: t }));
    if (end) events.push({ kind: 'end', ts: end.started_at || end.created_at, data: end });
    events.sort((a, b) => (a.ts || '').localeCompare(b.ts || ''));

    const stats = `<span>tokens ${turn.total_input_tokens || 0}→${turn.total_output_tokens || 0}</span>` +
                  ((turn.total_cost_usd || 0) > 0 ? `<span>$${turn.total_cost_usd.toFixed(4)}</span>` : '') +
                  `<span>${llms.length} 次 LLM · ${tools.length} 次工具</span>`;

    return `
        <details class="trace-turn" open>
            <summary class="trace-turn-head">
                <span class="trace-turn-idx">#${idx}</span>
                <span class="trace-turn-time">${started || '--:--:--'}</span>
                <span class="trace-turn-title">${preview || '(空)'}</span>
                <span class="trace-turn-stats">${stats}</span>
            </summary>
            <div class="trace-turn-body">
                ${userMsg ? _renderTraceMessage(userMsg) : ''}
                <div class="trace-events">
                    ${events.map(e => _renderTraceEvent(e)).join('') || '<div class="trace-empty-events">（无 LLM / 工具调用）</div>'}
                </div>
                ${asstMsg ? _renderTraceMessage(asstMsg) : ''}
            </div>
        </details>
    `;
}

function _renderTraceEvent(ev) {
    const ts = (ev.ts || '').slice(11, 19);
    if (ev.kind === 'llm') {
        const l = ev.data;
        const action = escHtml(l.action || '');
        const model = escHtml(l.model || '');
        const dur = l.duration_ms ? `${l.duration_ms}ms` : '';
        const tokens = `${l.input_tokens || 0}→${l.output_tokens || 0}`;
        const cost = (l.cost_usd || 0) > 0 ? ` · $${Number(l.cost_usd).toFixed(4)}` : '';
        const isCompact = action === 'compact_history';
        const badge = isCompact ? '<span class="trace-badge trace-badge-nested">嵌套 · 压缩</span>' : '';
        return `<div class="trace-ev trace-ev-llm ${isCompact ? 'trace-ev-nested' : ''}">
            <span class="trace-ev-time">${ts}</span>
            <span class="trace-ev-icon">🤖</span>
            <span class="trace-ev-main">${action || 'llm'} <span class="trace-ev-sub">${model}</span> ${badge}</span>
            <span class="trace-ev-meta">${tokens} · ${dur}${cost}</span>
        </div>`;
    }
    if (ev.kind === 'tool') {
        const t = ev.data;
        const name = escHtml(t.tool_name || '');
        const inp = escHtml((t.input_summary || '').slice(0, 80));
        const out = escHtml((t.output_summary || '').slice(0, 80));
        const dur = t.duration_ms ? `${Math.round(t.duration_ms)}ms` : '';
        const bad = t.success ? '' : ' trace-ev-fail';
        const errBlob = t.error_msg ? `<div class="trace-ev-err">${escHtml(t.error_msg.slice(0, 200))}</div>` : '';
        return `<div class="trace-ev trace-ev-tool${bad}">
            <span class="trace-ev-time">${ts}</span>
            <span class="trace-ev-icon">🔧</span>
            <span class="trace-ev-main">${name} ${inp ? `<span class="trace-ev-sub">${inp}</span>` : ''}</span>
            <span class="trace-ev-meta">${dur}</span>
            ${out ? `<div class="trace-ev-out">→ ${out}</div>` : ''}
            ${errBlob}
        </div>`;
    }
    // session_end
    const t = ev.data;
    const reason = escHtml((t.output_summary || '').replace(/^reason:/, ''));
    const stats = escHtml(t.input_summary || '');
    return `<div class="trace-ev trace-ev-end">
        <span class="trace-ev-time">${ts}</span>
        <span class="trace-ev-icon">🏁</span>
        <span class="trace-ev-main">query_engine:done <span class="trace-ev-sub">${reason}</span></span>
        <span class="trace-ev-meta">${stats}</span>
    </div>`;
}

function _renderTraceMessage(m) {
    const role = m.role === 'user' ? '👤 用户' : '🤖 助手';
    const cls = m.role === 'user' ? 'trace-msg-user' : 'trace-msg-asst';
    const ts = (m.created_at || '').slice(11, 19);
    const thinkHtml = _renderTraceThinking(m);
    return `<div class="trace-msg ${cls}">
        <span class="trace-msg-head">${role}<span class="trace-msg-time">${ts}</span></span>
        <div class="trace-msg-body">${escHtml((m.content || '').slice(0, 500))}</div>
        ${thinkHtml}
    </div>`;
}

/** trace 页专用的思考渲染：只抽 reasoning 文本
 *  聊天面板那份把工具步骤也塞进思考里，但 trace 已经把每一次工具调用作为独立
 *  event 展示了，这里再画一遍就是重复。旧的平铺格式（纯工具列表、无 reasoning）
 *  在这里直接为空 —— 那些步骤 event 也覆盖到了。
 */
function _renderTraceThinking(m) {
    if (m.role !== 'assistant') return '';
    const thinking = m.thinking;
    if (!Array.isArray(thinking) || !thinking.length) return '';

    const chunks = [];
    for (const r of thinking) {
        if (!r || typeof r !== 'object') continue;
        if (r.reasoning && String(r.reasoning).trim()) {
            chunks.push({ round: r.round, text: String(r.reasoning) });
        }
        // 新格式：events 里 type='thinking' 的 text 段（穿插在工具调用之间）
        if (Array.isArray(r.events)) {
            for (const ev of r.events) {
                if (ev && ev.type === 'thinking' && ev.text && String(ev.text).trim()
                    && ev.text !== r.reasoning) {  // 避免和 reasoning 重复
                    chunks.push({ round: r.round, text: String(ev.text) });
                }
            }
        }
    }
    if (!chunks.length) return '';

    const first = chunks[0].text.replace(/\s+/g, ' ').slice(0, 80);
    const preview = escHtml(first) + (chunks[0].text.length > 80 ? '…' : '');
    const body = chunks.map(c => `
        <div class="trace-think-round">
            ${c.round != null ? `<span class="trace-think-badge">R${c.round}</span>` : ''}
            <div class="trace-think-text">${escHtml(c.text)}</div>
        </div>
    `).join('');
    return `<details class="trace-think">
        <summary class="trace-think-head">
            <span class="trace-think-icon">✦</span>
            <span>思考过程 · ${chunks.length} 段</span>
            <span class="trace-think-preview">${preview}</span>
        </summary>
        <div class="trace-think-body">${body}</div>
    </details>`;
}

// ==================== 全局对话追踪 modal（项目列表页入口）====================
// 项目内 AI 助手的会话在项目详情页看；全局 AI 助手（chat_sessions.project_id
// IS NULL）的会话只能在这里看。两个 scope 从不混，是用户的明确选择。
let _globalChatTraceSessions = [];
let _globalChatTraceCurrentSid = null;

function showGlobalChatTraceModal() {
    const modal = document.getElementById('globalChatTraceModal');
    if (!modal) return;
    modal.style.display = 'flex';
    loadGlobalChatTrace();
}

function closeGlobalChatTraceModal() {
    const modal = document.getElementById('globalChatTraceModal');
    if (modal) modal.style.display = 'none';
}

async function loadGlobalChatTrace() {
    const sel = document.getElementById('globalChatTraceSessionSel');
    const body = document.getElementById('globalChatTraceBody');
    if (!sel || !body) return;
    body.innerHTML = '<div class="chat-trace-empty">加载全局会话列表…</div>';
    try {
        // 全局会话在 /api/chat/sessions（`global_chat_router`），
        // 它的实现是 list_global_sessions，写死 `WHERE project_id IS NULL`，
        // 不接受 project_id 参数
        const r = await requestRaw(`${API}/chat/sessions?limit=100`);
        const d = await r.json();
        _globalChatTraceSessions = d.sessions || [];
    } catch (e) {
        body.innerHTML = `<div class="chat-trace-empty">加载失败：${escHtml(e.message)}</div>`;
        return;
    }
    if (!_globalChatTraceSessions.length) {
        sel.innerHTML = '<option value="">（暂无全局会话）</option>';
        body.innerHTML = '<div class="chat-trace-empty">还没有全局 AI 助手会话。到项目列表页的全局 AI 助手发条消息就会有了。</div>';
        return;
    }
    sel.innerHTML = _globalChatTraceSessions.map(s => {
        const title = escHtml(s.title || '(无标题)');
        const cnt = s.message_count || 0;
        const when = (s.updated_at || '').slice(5, 16).replace('T', ' ');
        return `<option value="${escHtml(s.id)}">${title} · ${cnt} 条 · ${when}</option>`;
    }).join('');
    if (!_globalChatTraceCurrentSid || !_globalChatTraceSessions.some(s => s.id === _globalChatTraceCurrentSid)) {
        _globalChatTraceCurrentSid = _globalChatTraceSessions[0].id;
    }
    sel.value = _globalChatTraceCurrentSid;
    await loadGlobalChatTraceDetail();
}

async function loadGlobalChatTraceDetail() {
    const sel = document.getElementById('globalChatTraceSessionSel');
    const body = document.getElementById('globalChatTraceBody');
    const meta = document.getElementById('globalChatTraceMeta');
    if (!sel || !body) return;
    const sid = sel.value;
    if (!sid) return;
    _globalChatTraceCurrentSid = sid;
    body.innerHTML = '<div class="chat-trace-empty">加载对话轨迹…</div>';
    if (meta) meta.textContent = '';
    let data;
    try {
        // 全局 trace 端点：/api/chat/sessions/{sid}/trace（get_global_session_trace）
        const r = await requestRaw(`${API}/chat/sessions/${encodeURIComponent(sid)}/trace`);
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        data = await r.json();
    } catch (e) {
        body.innerHTML = `<div class="chat-trace-empty">加载失败：${escHtml(e.message)}</div>`;
        return;
    }
    _renderChatTraceInto(data, body, meta);
}

// 把渲染逻辑抽出来，两个入口（项目内 tab / 全局 modal）共用
function _renderChatTraceInto(data, bodyEl, metaEl) {
    const turns = data.turns || [];
    const orphans = data.orphan_messages || [];

    if (metaEl) {
        const totalIn = turns.reduce((a, t) => a + (t.total_input_tokens || 0), 0);
        const totalOut = turns.reduce((a, t) => a + (t.total_output_tokens || 0), 0);
        const totalCost = turns.reduce((a, t) => a + (t.total_cost_usd || 0), 0);
        metaEl.innerHTML =
            `<span>共 ${turns.length} 轮</span>` +
            `<span>tokens ${totalIn}→${totalOut}</span>` +
            (totalCost > 0 ? `<span>$${totalCost.toFixed(4)}</span>` : '') +
            (orphans.length ? `<span class="chat-trace-warn">${orphans.length} 条未追踪</span>` : '');
    }

    if (!turns.length && !orphans.length) {
        bodyEl.innerHTML = '<div class="chat-trace-empty">这个会话还没有可追踪的对话（可能都是老数据，没有 turn_id）。</div>';
        return;
    }

    const parts = [];
    turns.forEach((t, i) => parts.push(_renderTraceTurn(t, i + 1)));
    if (orphans.length) {
        parts.push(`<div class="trace-turn trace-turn-orphan">
            <div class="trace-turn-head">
                <span class="trace-turn-badge">未追踪</span>
                <span class="trace-turn-title">${orphans.length} 条老消息（无 turn_id）</span>
            </div>
            <div class="trace-turn-body">
                ${orphans.map(m => _renderTraceMessage(m)).join('')}
            </div>
        </div>`);
    }
    bodyEl.innerHTML = parts.join('');
}

async function loadStats() {
    if (!projectState.currentProjectId) return;
    const grid = document.getElementById('statsGrid');

    try {
        const data = await api(`/projects/${projectState.currentProjectId}/stats`);

        // 顶部卡片
        let html = `
            <div class="stat-card">
                <div class="stat-value">${data.total_tickets || 0}</div>
                <div class="stat-label">总工单数</div>
            </div>
            <div class="stat-card">
                <div class="stat-value" style="color:var(--success);">${data.completed_tickets || 0}</div>
                <div class="stat-label">已完成</div>
            </div>
            <div class="stat-card">
                <div class="stat-value" style="color:var(--accent);">${data.completion_rate || 0}%</div>
                <div class="stat-label">完成率</div>
            </div>
            <div class="stat-card">
                <div class="stat-value" style="color:var(--warning);">${Object.keys(data.requirement_stats || {}).reduce((s, k) => s + (data.requirement_stats[k] || 0), 0)}</div>
                <div class="stat-label">总需求数</div>
            </div>`;

        // 工单状态分布
        const ticketStats = data.ticket_stats || {};
        const total = data.total_tickets || 1;
        if (Object.keys(ticketStats).length > 0) {
            html += `<div class="stat-section" style="grid-column: 1 / -1;"><h3>工单状态分布</h3><div class="stat-bar-list">`;
            for (const [status, count] of Object.entries(ticketStats)) {
                const pct = Math.round(count / total * 100);
                html += `
                    <div class="stat-bar-item">
                        <span class="stat-bar-label">${getStatusLabel(status)}</span>
                        <div class="stat-bar"><div class="stat-bar-fill" style="width:${pct}%; background:${getStatusColor(status)};"></div></div>
                        <span class="stat-bar-value">${count}</span>
                    </div>`;
            }
            html += `</div></div>`;
        }

        // 模块分布
        const moduleStats = data.module_stats || {};
        if (Object.keys(moduleStats).length > 0) {
            html += `<div class="stat-section" style="grid-column: 1 / -1;"><h3>模块分布</h3><div class="stat-bar-list">`;
            for (const [mod, count] of Object.entries(moduleStats)) {
                const pct = Math.round(count / total * 100);
                html += `
                    <div class="stat-bar-item">
                        <span class="stat-bar-label">${escHtml(mod)}</span>
                        <div class="stat-bar"><div class="stat-bar-fill" style="width:${pct}%; background:var(--accent);"></div></div>
                        <span class="stat-bar-value">${count}</span>
                    </div>`;
            }
            html += `</div></div>`;
        }

        // Agent 工作量
        const agentStats = data.agent_stats || {};
        if (Object.keys(agentStats).length > 0) {
            const maxAgent = Math.max(...Object.values(agentStats), 1);
            html += `<div class="stat-section" style="grid-column: 1 / -1;"><h3>Agent 工作量</h3><div class="stat-bar-list">`;
            for (const [agent, count] of Object.entries(agentStats)) {
                const pct = Math.round(count / maxAgent * 100);
                html += `
                    <div class="stat-bar-item">
                        <span class="stat-bar-label">${escHtml(agent)}</span>
                        <div class="stat-bar"><div class="stat-bar-fill" style="width:${pct}%; background:var(--primary);"></div></div>
                        <span class="stat-bar-value">${count}</span>
                    </div>`;
            }
            html += `</div></div>`;
        }

        grid.innerHTML = html;

        // ── 效率统计（异步追加，不阻塞基础统计渲染）──
        _loadEfficiencyStats(grid);
    } catch (e) {
        grid.innerHTML = `<div class="empty-state" style="grid-column:1/-1;"><p>加载失败: ${escHtml(e.message)}</p></div>`;
    }
}

async function _loadEfficiencyStats(grid) {
    if (!projectState.currentProjectId) return;
    try {
        const ef = await api(`/projects/${projectState.currentProjectId}/efficiency`);
        let html = '';

        // ── 交付周期 ──
        const delivery = ef.delivery || {};
        const avgDays = delivery.avg_delivery_days;
        const completedReqs = delivery.completed_requirements || 0;
        html += `<div class="stat-section eff-section" style="grid-column:1/-1;">
            <h3>📦 需求交付效率</h3>
            <div class="eff-summary-row">
                <div class="eff-kpi">
                    <div class="eff-kpi-val">${avgDays != null ? avgDays.toFixed(1) + ' 天' : '--'}</div>
                    <div class="eff-kpi-label">平均交付周期</div>
                </div>
                <div class="eff-kpi">
                    <div class="eff-kpi-val" style="color:var(--success);">${completedReqs}</div>
                    <div class="eff-kpi-label">已完成需求</div>
                </div>`;
        const probe = ef.smart_probe || {};
        if (probe.avg_score != null) {
            html += `<div class="eff-kpi">
                <div class="eff-kpi-val" style="color:var(--accent);">${probe.avg_score.toFixed(1)} <span style="font-size:13px;font-weight:400;">/ 25</span></div>
                <div class="eff-kpi-label">Smart Probe 清晰度均分（${probe.sample_count} 条）</div>
            </div>`;
        }
        html += `</div>`;
        // 最近需求交付列表
        const recentReqs = (delivery.recent_requirements || []).slice(0, 8);
        if (recentReqs.length) {
            html += `<table class="eff-table"><thead><tr><th>需求</th><th>耗时</th><th>状态</th></tr></thead><tbody>`;
            for (const r of recentReqs) {
                const days = r.days != null ? r.days + ' 天' : '--';
                const statusColor = r.completed ? 'var(--success)' : 'var(--text-muted)';
                html += `<tr><td class="eff-table-title">${escHtml(r.title)}</td><td>${days}</td><td style="color:${statusColor};">${r.completed ? '✅ 完成' : '🔄 进行中'}</td></tr>`;
            }
            html += `</tbody></table>`;
        }
        html += `</div>`;

        // ── Agent LLM 耗时 + Token 消耗 ──
        const agentTime = ef.agent_time || [];
        if (agentTime.length) {
            const maxSec = Math.max(...agentTime.map(a => a.total_seconds), 1);
            const totalIn  = agentTime.reduce((s, a) => s + (a.input_tokens  || 0), 0);
            const totalOut = agentTime.reduce((s, a) => s + (a.output_tokens || 0), 0);
            const fmtK = n => n >= 1000 ? (n / 1000).toFixed(1) + 'K' : String(n);
            html += `<div class="stat-section eff-section" style="grid-column:1/-1;">
                <h3>⏱️ Agent LLM 耗时 &amp; Token 消耗</h3>
                <div style="font-size:11px;color:var(--text-muted);margin-bottom:10px;">
                    合计 Input ${fmtK(totalIn)} · Output ${fmtK(totalOut)} tokens
                </div>
                <table class="eff-table"><thead><tr>
                    <th>Agent</th><th>调用次数</th><th>总耗时</th><th>均耗时</th>
                    <th>Input Token</th><th>Output Token</th>
                </tr></thead><tbody>`;
            for (const a of agentTime) {
                const pct  = Math.round(a.total_seconds / maxSec * 100);
                const mins = (a.total_seconds / 60).toFixed(1);
                html += `<tr>
                    <td style="font-weight:500;">${escHtml(a.agent)}</td>
                    <td>${a.calls}</td>
                    <td>
                        <div style="display:flex;align-items:center;gap:6px;">
                            <div style="width:60px;height:5px;border-radius:3px;background:var(--bg);">
                                <div style="width:${pct}%;height:100%;border-radius:3px;background:var(--accent);"></div>
                            </div>
                            <span>${mins} 分</span>
                        </div>
                    </td>
                    <td style="color:var(--text-muted);">${a.avg_seconds}s</td>
                    <td style="color:var(--primary-light);">${fmtK(a.input_tokens || 0)}</td>
                    <td style="color:var(--success);">${fmtK(a.output_tokens || 0)}</td>
                </tr>`;
            }
            html += `</tbody></table></div>`;
        }

        // ── Reflexion 返工排行 ──
        const rework = (ef.rework || {}).top_tickets || [];
        if (rework.length) {
            html += `<div class="stat-section eff-section" style="grid-column:1/-1;"><h3>🔁 Reflexion 返工排行</h3>
                <table class="eff-table"><thead><tr><th>工单</th><th>返工次数</th></tr></thead><tbody>`;
            for (const t of rework.slice(0, 8)) {
                const barW = Math.round(t.rework_count / (rework[0].rework_count || 1) * 100);
                html += `<tr><td class="eff-table-title">${escHtml(t.title)}</td>
                    <td><div style="display:flex;align-items:center;gap:8px;">
                        <div style="flex:1;height:6px;border-radius:3px;background:var(--bg);">
                            <div style="width:${barW}%;height:100%;border-radius:3px;background:var(--warning);"></div>
                        </div>
                        <span style="color:var(--warning);font-weight:600;">${t.rework_count}</span>
                    </div></td></tr>`;
            }
            html += `</tbody></table></div>`;
        }

        // 追加到 grid
        const div = document.createElement('div');
        div.style.cssText = 'display:contents;';
        div.innerHTML = html;
        grid.appendChild(div);
    } catch (e) {
        console.warn('[efficiency] 加载失败', e);
    }
}

export {
    closeGlobalChatTraceModal,
    closeJobLogPanel,
    deleteReq,
    loadAgentMonitor,
    loadChatTrace,
    loadChatTraceDetail,
    loadFlowPage,
    loadGlobalChatTrace,
    loadGlobalChatTraceDetail,
    loadJobLogs,
    loadPipeline,
    loadStats,
    openPipeline,
    scrollToPipelineLogs,
    showGlobalChatTraceModal,
    showRequirementDetail,
    startAgentMonitor,
    stopAgentMonitor,
    switchJobLogTab,
    toggleExpandJobs,
};
