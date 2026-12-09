import { API } from '../app.js';
import { isVideoFile } from './dom/video-preview.js';
import { getStatusLabel, showToast, toggleBlock } from './agents.js';
import { api, requestRaw } from './api.js';
import { _linkifyErrors, _projectTraitsList, selectTicketForChat } from './chat-files.js';
import { toggleChatPanel } from './chat-panel.js';
import {
    _CLI_TASKS_MEM, _TASKS_BY_ID, _TICKET_CMD_REF, _TICKET_TASK_INDEX, _isSyntheticTicketRun,
    _logTaskId, _openTicketTasksPanel, _refreshTasksPanel, _selectTaskItem, _taskStatusIsLive,
    _ticketIdForTask,
} from './chat-thinking.js';
import { showFileDiff } from './delivery.js';
import { createRenderActions } from './dom/list-controls.js';
import { escHtml, escapeHtml } from './dom/text.js';
import { builtinPreviewHref, previewHref } from './preview-url.js';
import { adsShell } from './shell.js';
import { chatState, projectState, ticketState } from './state.js';
import { toggleTicketFullscreen } from './ticket-artifacts.js';
import { closeDrawer } from './ticket-artifacts.js';
import { switchTab } from './navigation.js';
import { openTicketDrawer } from './ticket-drawer.js';
import { openSpecEvidence, specPhase } from './ticket-spec.js';
import { _loadUnifiedTimeline, renderCommentBubble, submitLogComment, toggleLogCommentBox } from './timeline.js';
import { formatTime, openRepoFileInTab } from './workspace-files.js';

// ==================== 操作日志 ====================

async function loadLogs() {
    const controls = createRenderActions();
    if (!projectState.currentProjectId) return;
    const timeline = document.getElementById('logTimeline');

    try {
        const data = await api(`/projects/${projectState.currentProjectId}/logs?limit=100`);
        const logs = data.logs || [];

        if (logs.length === 0) {
            timeline.innerHTML = '<div class="empty-state"><div class="emoji">📝</div><p>暂无操作日志</p></div>';
            return;
        }

        controls.mount(timeline, logs.map(l => renderLogItem(controls, l)).join(''));
    } catch (e) {
        timeline.innerHTML = `<div class="empty-state"><p>加载失败: ${escHtml(e.message)}</p></div>`;
    }
}

/**
 * 把日志消息里的工单 ID 变成可点击链接。
 * 匹配：
 *   - "工单 381b8b"  (6位十六进制后缀)
 *   - "TK-20260514-xxxxxx" (完整工单 ID)
 */
function _linkifyTicketIds(controls, text, hintTicketId) {
    if (!text) return '';
    // 先 escHtml
    let html = escHtml(text);
    // 匹配 "工单 381b8b" 或 "工单 c0ae70" (括号或空格后的6字符十六进制)
    html = html.replace(/工单[\s(（]+([0-9a-f]{6,8})/gi, (m, shortId) => {
        const onClick = event => { event.stopPropagation(); _openTicketByShortId(shortId); };
        return `工单 <a class="log-ticket-link" ${controls.click(onClick)} title="打开工单 ${shortId}">${shortId}</a>`;
    });
    // 匹配完整 TK-YYYYMMDD-xxxxxx
    html = html.replace(/(TK-\d{8}-[0-9a-f]{6})/gi, (m, fullId) => {
        const onClick = event => { event.stopPropagation(); openTicketDrawer(fullId); };
        return `<a class="log-ticket-link" ${controls.click(onClick)} title="打开工单 ${fullId}">${m}</a>`;
    });
    return html;
}

function _openTicketByShortId(shortId) {
    if (!projectState.currentProjectId) return;
    // 从页面已有数据里找完整 ticket_id
    const allCards = document.querySelectorAll('[data-ticket-id],[id^="ticket-"]');
    for (const el of allCards) {
        const tid = el.dataset.ticketId || el.id;
        if (tid && tid.endsWith(shortId)) {
            openTicketDrawer(tid);
            return;
        }
    }
    // fallback: API 查询
    requestRaw(`${API}/projects/${projectState.currentProjectId}/tickets?search=${shortId}`)
        .then(r => r.json())
        .then(d => {
            const t = (d.tickets || []).find(t => t.id.endsWith(shortId));
            if (t) openTicketDrawer(t.id);
            else showToast(`找不到工单 ${shortId}`, 'warning');
        }).catch(() => showToast(`找不到工单 ${shortId}`, 'warning'));
}

/** 三层专属 log action 的紧凑渲染 */
function _renderLayerLogItem(controls, log, meta, inTicket) {
    const LAYER_COLORS = { spec: '#a855f7', discipline: '#f59e0b', harness: '#3b82f6' };
    const color = LAYER_COLORS[meta.layer] || '#888';
    let detail = '';
    let outputSummary = '';
    let errorsSummary = '';
    let cmdLine = '';
    let checkpointId = '';
    let restorable = false;
    let cpTrigger = '';
    try {
        const d = JSON.parse(log.detail || '{}');
        if (log.action === 'phase_reset') {
            detail = `从 <b>${escHtml(d.from_phase || '?')}</b> 重置 · ${escHtml(d.reason || '')}`;
        } else if (log.action === 'change_detected') {
            detail = `${escHtml(d.type || '?')} · ${escHtml(d.reason || '')} · <i>${escHtml((d.comment_preview || '').slice(0, 40))}</i>`;
        } else if (log.action === 'superpowers_skill') {
            detail = escHtml((d.skills || []).join(' · '));
        } else if (log.action.startsWith('openspec_')) {
            detail = escHtml(d.output ? d.output.slice(0, 80) : (d.message || ''));
        } else if (log.action === 'checkpoint' || log.action === 'checkpoint_restore') {
            detail = escHtml(d.message || '');
            checkpointId = d.checkpoint_id || '';
            restorable = !!d.restorable && !!checkpointId;
            cpTrigger = d.trigger || '';
        } else {
            detail = escHtml(d.message || '');
            checkpointId = d.checkpoint_id || '';
            restorable = !!d.restorable && !!checkpointId;
        }
        outputSummary = d.output_summary || '';
        errorsSummary = d.errors_summary || '';
        cmdLine = d.command || '';
    } catch { detail = escHtml(log.detail || ''); }

    // 有详细输出时加展开区
    const expandId = `layer-expand-${log.id || Math.random().toString(36).slice(2)}`;
    const hasExpand = !!(outputSummary || errorsSummary);
    let errorsHtml = '';
    if (errorsSummary) {
        try {
            const errs = JSON.parse(errorsSummary);
            errorsHtml = errs.map(e =>
                `<div style="margin:2px 0;">${_linkifyErrors(controls, `${e.file}${e.line ? ':' + e.line : ''}: ${e.msg}`)}</div>`
            ).join('');
        } catch { errorsHtml = escHtml(errorsSummary.slice(0, 300)); }
    }
    const expandHtml = hasExpand ? `
        <div id="${expandId}" class="log-item-expand" style="display:none;max-height:300px;overflow-y:auto;">
            ${cmdLine ? `<div class="log-expand-row"><span class="log-expand-label">命令</span><code style="font-size:10px;word-break:break-all;">${escHtml(cmdLine)}</code></div>` : ''}
            ${errorsHtml ? `<div class="log-expand-row"><span class="log-expand-label log-expand-err">错误</span><div style="font-size:11px;">${errorsHtml}</div></div>` : ''}
            ${outputSummary ? `<div class="log-expand-row"><span class="log-expand-label">输出</span><pre style="font-size:10px;max-height:200px;overflow-y:auto;white-space:pre-wrap;word-break:break-all;">${_linkifyErrors(controls, outputSummary)}</pre></div>` : ''}
        </div>` : '';

    const tid = log.ticket_id || ticketState.currentTimelineTicketId || '';
    const restoreBtn = restorable && tid && checkpointId
        ? `<button type="button" class="btn-text-sm" style="margin-left:auto;color:${color};font-size:11px;"
                ${controls.click(event => { event.stopPropagation(); restoreTicketCheckpoint(tid,checkpointId); })}
                title="还原到此 Checkpoint 之后的文件改动将被撤销">↩️ 还原到此</button>`
        : '';

    return `
        <div class="log-item info layer-${meta.layer}" data-log-id="${escHtml(log.id || '')}" data-action="${escHtml(log.action || '')}" data-to-status="${escHtml(log.to_status || '')}" style="border-left-color:${color}40;padding:5px 10px 5px 14px;"${hasExpand ? ` ${controls.click(() => toggleBlock(expandId))} style="cursor:pointer;border-left-color:${color}40;padding:5px 10px 5px 14px;"` : ''}>
            ${_logDotHotspot(controls)}
            <div class="log-header" style="gap:5px;">
                <span style="color:${color};font-size:12px;">${meta.icon}</span>
                <span class="log-agent" style="color:${color};">${escHtml(meta.label)}${cpTrigger ? ` · ${escHtml(cpTrigger)}` : ''}</span>
                ${hasExpand ? `<span class="log-expand-link" style="font-size:10px;color:${color};opacity:.6;">展开 ▼</span>` : ''}
                ${restoreBtn}
                ${inTicket && specPhase(log.action) ? `<button type="button" class="btn-text-sm spec-event-link" ${controls.click(event => {
                    event.stopPropagation(); openSpecEvidence(tid,specPhase(log.action),log);
                })}>查看产物</button> <button type="button" class="btn-text-sm" ${controls.click(event => {
                    event.stopPropagation();
                    const pid=projectState.currentProjectId;
                    if (!pid || log.project_id && log.project_id!==pid) return;
                    closeDrawer({persistRight:false});
                    switchTab('canvas',{pid,tid,scope:tid,view:'flow',key:'event:'+log.id,expanded:['stage:'+(log._stage||'@other')]});
                })}>定位到画布</button>` : ''}
                ${_taskLinkHtml(controls, log)}
                ${_chatLinkHtml(controls, log)}
                <span class="log-time">${formatTime(log.created_at)}</span>
            </div>
            ${detail ? `<div style="font-size:11px;color:var(--text-muted);margin-top:2px;">${detail}</div>` : ''}
            ${expandHtml}
        </div>`;
}

async function restoreTicketCheckpoint(ticketId, checkpointId) {
    if (!projectState.currentProjectId || !ticketId || !checkpointId) return;
    if (!confirm('还原到此 Checkpoint？\n其后由 Agent 写入的文件将恢复为该时刻内容（新建文件会删除）。\n\n策略：Checkpoint 快照还原（不依赖 Git 历史）')) return;
    try {
        const res = await api(
            `/projects/${projectState.currentProjectId}/tickets/${ticketId}/checkpoints/${checkpointId}/restore`,
            { method: 'POST', body: { confirm: true } },
        );
        const restoredN = (res?.restored || []).length;
        const deletedN = (res?.deleted || []).length;
        const n = restoredN + deletedN;
        const skippedN = (res?.skipped || []).length;
        const errN = (res?.errors || []).length;
        if (res?.ok === false && n === 0) {
            showToast(`还原失败：${res.error || '未知错误'}`, 'error');
        } else if (errN || skippedN) {
            const bits = [`已还原 ${n} 项`];
            if (skippedN) bits.push(`跳过 ${skippedN}`);
            if (errN) bits.push(`错误 ${errN}`);
            if (res.commit_hash) bits.push(String(res.commit_hash).slice(0, 8));
            showToast(bits.join(' · '), 'warning');
            if (errN && Array.isArray(res.errors)) {
                console.warn('checkpoint restore errors', res.errors);
            }
        } else {
            showToast(`已还原 ${n} 项` + (res.commit_hash ? ` · ${String(res.commit_hash).slice(0, 8)}` : ''), 'success');
        }
        if (typeof _loadUnifiedTimeline === 'function') _loadUnifiedTimeline(ticketId);
    } catch (e) {
        showToast(`还原失败: ${e.message}`, 'error');
    }
}

function renderLogItem(controls, log, inTicket = false) {
    // ── 三层标注配置 ────────────────────────────────────────────────────────
    const LAYER_STYLE = {
        spec:       { icon: '📐', label: '规范层', color: '#a855f7', cls: 'layer-spec' },
        discipline: { icon: '⚡', label: '纪律层', color: '#f59e0b', cls: 'layer-discipline' },
        harness:    { icon: '🔧', label: '编排层', color: '#3b82f6', cls: 'layer-harness' },
    };
    const layerStyle = LAYER_STYLE[log.layer] || null;

    // 三层专属 action 快捷渲染
    const LAYER_ACTIONS = {
        openspec_propose_started: { icon: '📐', label: 'OpenSpec Propose 启动', layer: 'spec' },
        openspec_propose:        { icon: '📐', label: 'OpenSpec Propose 完成', layer: 'spec' },
        openspec_propose_partial:{ icon: '📐', label: 'OpenSpec Propose 部分完成', layer: 'spec' },
        openspec_propose_failed: { icon: '📐', label: 'OpenSpec Propose 失败', layer: 'spec' },
        openspec_artifact:       { icon: '📐', label: 'OpenSpec 单件已生成', layer: 'spec' },
        openspec_apply_started:  { icon: '📐', label: 'OpenSpec Apply 启动', layer: 'spec' },
        openspec_apply:          { icon: '📐', label: 'OpenSpec Apply 完成', layer: 'spec' },
        openspec_apply_partial:  { icon: '📐', label: 'OpenSpec Apply 部分完成', layer: 'spec' },
        openspec_apply_failed:   { icon: '📐', label: 'OpenSpec Apply 失败', layer: 'spec' },
        openspec_verify:         { icon: '📐', label: 'OpenSpec Verify 通过 ✅', layer: 'spec' },
        openspec_verify_failed:  { icon: '📐', label: 'OpenSpec Verify 失败 ❌', layer: 'spec' },
        openspec_archive:        { icon: '📐', label: 'OpenSpec Archive 完成', layer: 'spec' },
        checkpoint:              { icon: '💾', label: 'Checkpoint 快照', layer: 'harness' },
        checkpoint_restore:      { icon: '↩️', label: 'Checkpoint 还原', layer: 'harness' },
        revert:                  { icon: '↩️', label: 'Git 回滚', layer: 'harness' },
        superpowers_skill:       { icon: '⚡', label: 'Superpowers 约束已激活', layer: 'discipline' },
        phase_reset:             { icon: '🔄', label: '阶段重置', layer: 'harness' },
        change_detected:         { icon: '🔍', label: '变更检测', layer: 'harness' },
        milestone_architecture:  { icon: '🔧', label: '架构里程碑', layer: 'harness' },
        tool_start:              { icon: '🔧', label: '本地工具执行', layer: 'harness' },
        tool_done:               { icon: '🔧', label: '本地工具完成', layer: 'harness' },
    };
    if (LAYER_ACTIONS[log.action]) {
        return _renderLayerLogItem(controls, log, LAYER_ACTIONS[log.action], inTicket);
    }

    let detail = '';
    let inputSummary = '';
    let outputSummary = '';
    let errorMsg = '';
    let durationMs = null;
    let cliCmd = '';
    // 编译/流程详情（reject engine_compile 等日志的结构化字段）
    let compileCmd = '';
    let compileExit = null;
    let compileErrors = [];
    let compileWarnings = [];
    let compileRawTail = '';
    try {
        const parsed = JSON.parse(log.detail || '{}');
        detail        = parsed.message || '';
        const href = builtinPreviewHref(parsed.preview_url);
        if (href && detail.includes(parsed.preview_url)) detail = detail.replace(parsed.preview_url, () => href);
        inputSummary  = parsed.input_summary  || '';
        outputSummary = parsed.output_summary || '';
        // 后端有两种字段名：error_msg（tool_audit_log）和 error（ticket_logs blocked/ToolError）
        errorMsg      = parsed.error_msg || parsed.error || '';
        durationMs    = parsed.duration_ms    ?? null;
        cliCmd        = parsed.cli_cmd        || '';   // CLI 完整指令
        // 编译详情字段（UBT reject 日志携带 command/exit_code/errors/warnings/raw_tail）
        compileCmd      = Array.isArray(parsed.command) ? parsed.command.join(' ') : (parsed.command || '');
        compileExit     = parsed.exit_code ?? null;
        compileErrors   = Array.isArray(parsed.errors)   ? parsed.errors   : [];
        compileWarnings = Array.isArray(parsed.warnings) ? parsed.warnings : [];
        compileRawTail  = parsed.raw_tail || '';

        // 错误详情补充：blocked/ToolError 日志把原始错误放在 parsed.error，没有 message 时把 error 提升为 detail
        if (!detail && errorMsg) detail = errorMsg;

        // ── REACT 工具调用（方案B）
        if (log.action === 'react_tool') {
            return _renderReactToolItem(controls, log, parsed);
        }
        // ── Agent 步骤打点（方案C）
        if (log.action === 'skill_step_start' || log.action === 'skill_step_done' || log.action === 'skill_step_error') {
            return _renderSkillStepItem(controls, log, parsed);
        }
    } catch {
        detail = log.detail || '';
    }

    // chat: 前缀的条目来自 AI 助手工具调用，加图标区分
    if ((log.action || '').startsWith('chat:')) {
        log = { ...log, _isChatTool: true };
    }

    // thought_done / tool_done / complete / generate_assets / accept / reject 有产出文件、报告、测试链接或图片时，追加展示
    let fileChipsHtml = '';
    let testBarHtml = '';
    try {
        const d = JSON.parse(log.detail || '{}');
        let fileNames = d.files ? [...d.files] : [];
        let filePaths = d.file_paths ? [...d.file_paths] : [];

        // complete 日志（develop/rework 完成）用 git_files：完整相对路径列表
        if (!fileNames.length && Array.isArray(d.git_files) && d.git_files.length) {
            filePaths = [...d.git_files];
            fileNames = d.git_files.map(p => String(p).replace(/\\/g, '/').split('/').pop());
        }

        // skill 人审 complete：outputs / artifacts.path（相对仓库）
        if (!fileNames.length && Array.isArray(d.outputs) && d.outputs.length) {
            filePaths = d.outputs.map(p => String(p || '').replace(/\\/g, '/'));
            fileNames = filePaths.map(p => p.split('/').pop());
        }
        if (!fileNames.length && Array.isArray(d.artifacts) && d.artifacts.length) {
            filePaths = d.artifacts.map(a => String((a && a.path) || '').replace(/\\/g, '/')).filter(Boolean);
            fileNames = filePaths.map(p => p.split('/').pop());
        }

        // 兼容老日志：从 message 里解析 "产出: a.cpp, b.h 等 N 个文件"
        if (!fileNames.length && d.message) {
            const m = d.message.match(/产出:\s*([^|]+)/);
            if (m) {
                fileNames = m[1].replace(/\s*等\s*\d+\s*个文件.*/, '').split(',').map(s => s.trim()).filter(Boolean);
                filePaths = [...fileNames]; // 老数据没有完整路径，点击只显示文件名
            }
        }

        // 补充后端回填的报告文件（如 dev-notes.md / code-review.md / acceptance-review.md）
        if (Array.isArray(log._report_files)) {
            log._report_files.forEach(rf => {
                const norm = String(rf || '').replace(/\\/g, '/');
                const bname = norm.split('/').pop();
                if (norm && !filePaths.includes(norm) && !fileNames.includes(bname)) {
                    filePaths.push(norm);
                    fileNames.push(bname);
                }
            });
        }

        const extraMedia = [];
        for (const arr of [log._media_paths, d.media_paths, d.screenshots]) {
            if (Array.isArray(arr)) {
                arr.forEach(item => {
                    const u = (item && typeof item === 'object') ? item.url : item;
                    if (u && typeof u === 'string' && !extraMedia.includes(u)) extraMedia.push(u);
                });
            }
        }

        testBarHtml = _renderTimelineTestBar(controls, log, d);

        if (fileNames.length || extraMedia.length) {
            fileChipsHtml = _renderFileChips(controls,
                fileNames, filePaths, log.ticket_id || '',
                Math.max(d.file_count || d.files_count || 0, fileNames.length),
                extraMedia,
            );
        }
    } catch {}

    const PREVIEW_LIMIT = 160;
    const isLong = detail.length > PREVIEW_LIMIT;
    const logId = 'log-' + (log.id || Math.random().toString(36).slice(2));

    // 把 detail 中的工单 ID（TK- 或 6位十六进制）转为可点击链接
    const detailHtml = _linkifyTicketIds(controls, detail, log.ticket_id);

    let messageHtml;
    if (isLong) {
        messageHtml = `<div class="log-message log-message-collapsible" id="${logId}">
            <div class="log-message-preview">${detailHtml}</div>
            <span class="log-expand-link" ${controls.click(() => toggleLogMessage(logId))}>展开 ▼</span>
        </div>`;
    } else {
        messageHtml = `<div class="log-message">${detailHtml}</div>`;
    }

    // 构建展开详情块（输入参数 + 输出摘要 + CLI指令 + 错误）
    // error/warn 级别或有错误内容时强制允许展开
    const expandId = 'logx-' + Math.random().toString(36).slice(2);
    const isError = log.level === 'error' || log.level === 'warn';

    // 编译/流程详情块：UBT reject 等日志的 command/exit_code/errors/warnings/raw_tail
    const hasCompileDetail = !!(compileCmd || compileExit !== null || compileErrors.length || compileWarnings.length || compileRawTail);
    let compileHtml = '';
    if (hasCompileDetail) {
        const errRows = compileErrors.slice(0, 20).map(e => {
            const fname = (e.file || '?').replace(/\\/g, '/').split('/').pop();
            const line  = e.line != null ? ':' + e.line : '';
            const code  = e.code ? `<span class="compile-err-code">${escHtml(e.code)}</span>` : '';
            const cat   = e.category ? `<span class="compile-err-cat">${escHtml(e.category)}</span>` : '';
            return `<div class="compile-err-row"><code class="compile-err-file">${escHtml(fname + line)}</code>${code}${cat}<span class="compile-err-msg">${escHtml((e.msg || '').slice(0, 200))}</span></div>`;
        }).join('');
        const moreErr = compileErrors.length > 20 ? `<div class="diag-more">…还有 ${compileErrors.length - 20} 个错误</div>` : '';
        const warnRows = compileWarnings.slice(0, 5).map(w => {
            const fname = (w.file || '?').replace(/\\/g, '/').split('/').pop();
            const line  = w.line != null ? ':' + w.line : '';
            return `<div class="compile-err-row compile-warn-row"><code class="compile-err-file">${escHtml(fname + line)}</code><span class="compile-err-msg">${escHtml((w.msg || '').slice(0, 160))}</span></div>`;
        }).join('');
        compileHtml = `
            ${compileCmd    ? `<div class="log-expand-row"><span class="log-expand-label">命令</span><code class="log-expand-val" style="font-family:monospace;font-size:10px;word-break:break-all;">${escHtml(compileCmd)}</code></div>` : ''}
            ${compileExit !== null ? `<div class="log-expand-row"><span class="log-expand-label">退出码</span><span class="log-expand-val ${compileExit === 0 ? '' : 'log-expand-err'}">${escHtml(String(compileExit))}${(compileExit !== 0 && !compileErrors.length && !compileRawTail) ? ' <span style="opacity:.7;">（无输出，疑似环境/进程问题）</span>' : ''}</span></div>` : ''}
            ${errRows  ? `<div class="log-expand-row"><span class="log-expand-label log-expand-err">错误(${compileErrors.length})</span><div class="compile-err-list">${errRows}${moreErr}</div></div>` : ''}
            ${warnRows ? `<div class="log-expand-row"><span class="log-expand-label">警告(${compileWarnings.length})</span><div class="compile-err-list">${warnRows}</div></div>` : ''}
            ${compileRawTail ? `<div class="log-expand-row"><span class="log-expand-label">原始日志</span><pre class="compile-raw-log">${escHtml(compileRawTail)}</pre></div>` : ''}`;
    }

    const hasExpand = (log._isChatTool && (inputSummary || outputSummary || errorMsg)) || cliCmd || (isError && errorMsg) || hasCompileDetail;
    const expandHtml = hasExpand ? `
        <div id="${expandId}" class="log-item-expand" style="display:${(isError && errorMsg) ? '' : 'none'};max-height:340px;overflow-y:auto;">
            ${cliCmd        ? `<div class="log-expand-row"><span class="log-expand-label">CLI</span><code class="log-expand-val" style="font-family:monospace;font-size:11px;word-break:break-all;">${escHtml(cliCmd)}</code></div>` : ''}
            ${inputSummary  ? `<div class="log-expand-row"><span class="log-expand-label">输入</span><span class="log-expand-val">${escHtml(inputSummary)}</span></div>`  : ''}
            ${outputSummary ? `<div class="log-expand-row"><span class="log-expand-label">结果</span><span class="log-expand-val">${escHtml(outputSummary)}</span></div>` : ''}
            ${errorMsg      ? `<div class="log-expand-row"><span class="log-expand-label log-expand-err">错误</span><span class="log-expand-val log-expand-err" style="white-space:pre-wrap;">${_linkifyErrors(controls, errorMsg)}</span></div>` : ''}
            ${compileHtml}
        </div>` : '';

    // 内联评论（绑定到本条 log 的评论）
    const inlineComments = (log._inline_comments || []);
    const inlineHtml = inlineComments.map(c => renderCommentBubble(controls, c)).join('');

    // 评论输入框（折叠，点 💬 按钮展开）
    const commentBoxId = 'logcmt-' + Math.random().toString(36).slice(2);
    const commentTicket = log.ticket_id || ticketState.currentTimelineTicketId || '';
    const commentBox = `
        <div id="${commentBoxId}" class="log-inline-comment-box" style="display:none;">
            <textarea class="log-inline-comment-input" placeholder="回复这条记录…" rows="2"></textarea>
            <div style="display:flex;gap:6px;justify-content:flex-end;margin-top:4px;">
                <button class="btn-sm" ${controls.click(() => document.getElementById(commentBoxId).style.display='none')}>取消</button>
                <button class="comment-send-btn btn-sm" ${controls.click(() => submitLogComment(commentTicket, log.id || '', commentBoxId))}>发送</button>
            </div>
        </div>`;

    const isRunningRow = Boolean(log._running);
    const runningRowHtml = isRunningRow
        ? `<span class="skill-step-running-badge"><span class="skill-step-spinner">⟳</span> 进行中…</span>`
        : '';
    let rowTaskHtml = _taskLinkHtml(controls, log);
    if (!rowTaskHtml && isRunningRow && (log.ticket_id || ticketState.currentTimelineTicketId)) {
        const rtid = log.ticket_id || ticketState.currentTimelineTicketId;
        rowTaskHtml = `<span class="log-task-link log-task-btn" title="在后台任务面板查看当前实时执行进度"
            ${controls.click(event => { event.stopPropagation(); openTaskFromLog(rtid,log.id); })}>📟 后台任务</span>`;
    }

    return `
        <div class="log-item ${log.level || 'info'}${isRunningRow ? ' log-item-running' : ''}${log._isChatTool ? ' log-chat-tool' : ''}${layerStyle ? ' ' + layerStyle.cls : ''}" data-log-id="${escHtml(log.id || '')}" data-action="${escHtml(log.action || '')}" data-to-status="${escHtml(log.to_status || '')}"${layerStyle ? ` style="border-left-color:${layerStyle.color}40;"` : ''}${hasExpand ? ` ${controls.click(() => toggleBlock(expandId))} style="cursor:pointer;${layerStyle ? `border-left-color:${layerStyle.color}40;` : ''}" title="点击展开详情"` : ''}>
            ${_logDotHotspot(controls)}
            <div class="log-header">
                ${layerStyle ? `<span class="layer-badge" style="color:${layerStyle.color};font-size:11px;opacity:.8;" title="${layerStyle.label}">${layerStyle.icon}</span>` : ''}
                <span class="log-agent">${log._isChatTool ? '💬 ' : ''}${escHtml(log.agent_type || 'System')}</span>
                <span class="log-action">${escHtml((log.action || '').replace(/^chat:/, '🔧 '))}</span>
                ${runningRowHtml}
                ${cliCmd ? `<span class="log-action" style="color:var(--text-muted);font-size:11px;">▶ CLI</span>` : ''}
                ${hasCompileDetail ? `<span class="log-compile-toggle" title="点击展开编译详情">详情 ▾</span>` : ''}
                ${log.from_status && log.to_status ? `
                    <span class="log-status-change">
                        ${getStatusLabel(log.from_status)} <span class="arrow">→</span> ${getStatusLabel(log.to_status)}
                    </span>` : ''}
                ${rowTaskHtml}
                ${_chatLinkHtml(controls, log)}
                <span class="log-time">${formatTime(log.created_at)}</span>
                <button class="log-comment-btn" title="评论此记录"
                    ${controls.click(event => { event.stopPropagation(); toggleLogCommentBox(commentBoxId); })}>💬</button>
            </div>
            ${messageHtml}
            ${testBarHtml}
            ${fileChipsHtml}
            ${expandHtml}
            ${_renderDiagnosisLink(controls, log)}
            ${inlineHtml}
            ${commentBox}
        </div>`;
}

// ==================== 时间轴圆点：可点击折叠 ====================
// 时间轴左侧那排圆点原本是纯 CSS 伪元素（`.log-item::before` / `.timeline-stage::before`）。
// **伪元素接不了事件**，所以点上去没反应 —— 看着像控件、其实是装饰。
// 这里在同样的位置铺一个真实的 `<span>` 热区（比圆点大一圈，好点），
// 圆点本身仍由伪元素画，视觉完全不变。

// ==================== 日志 → 后台任务面板 跳转 ====================
// 时间轴上「UBT 编译通过 (497s)」「完成 run_engine_compile」这类条目，
// 背后都有一份完整的控制台输出躺在后台任务面板里 —— 但之前没有任何入口，
// 只能自己开面板、在一串同名任务里靠时间戳猜是哪一条。
//
// 链接查的是 _TICKET_TASK_INDEX（建表时顺带产出的 logId → taskId 映射），
// **不是**另写一份判据去预测建表规则。第一版就是那么写的，结果规则漏收
// UE 那几类日志时判据跟着漏，截图里 UBT 编译那条反而没链接 —— 两份判据
// 只要各写各的，早晚对不上。现在只有一份规则，索引是它的副产物。

/** 日志条目上的「📟 后台记录」链接；索引里没有就不渲染（不留死链） */
function _taskLinkHtml(controls, log, label = '📟 后台记录') {
    const taskId = _logTaskId(log);
    if (!taskId) return '';
    const tid = log.ticket_id || ticketState.currentTimelineTicketId || '';
    if (!tid) return '';
    const isBtn = label !== '📟 后台记录';
    const cls = isBtn ? 'log-task-link log-task-btn' : 'log-task-link';
    return `<span class="${cls}" title="在后台任务面板查看这次执行的完整控制台输出"
        ${controls.click(event => { event.stopPropagation(); openTaskFromLog(tid,log.id); })}>${escHtml(label)}</span>`;
}

/**
 * 打开后台任务面板并选中这条日志对应的任务。
 * 面板是按工单过滤的（_tasksTicketFilter），所以先带着 ticketId 开，
 * 再在列表里把对应任务滚出来点上。
 */
async function openTaskFromLog(ticketId, logId) {
    if (!ticketId || !logId) return;
    if (typeof ticketState.ticketFullscreen !== 'undefined' && ticketState.ticketFullscreen) {
        toggleTicketFullscreen();
    }
    // 先打开面板、重建索引，再解析 id。以前先拼 titk-<logId> 再刷新，
    // thought_start 根本没建任务，刷新后内存表对不上，连着弹「没有对应的后台任务」。
    await _openTicketTasksPanel(ticketId);

    const taskId = (_TICKET_CMD_REF[ticketId] || {})[logId]
                || (_TICKET_TASK_INDEX[ticketId] || {})[logId]
                || '';
    let task = (taskId && (_TASKS_BY_ID[taskId] || _CLI_TASKS_MEM[taskId])) || null;
    if (!task) {
        const matchTicket = (t) => t && (
            t.ticket_id === ticketId
            || (typeof _ticketIdForTask === 'function' && _ticketIdForTask(t) === ticketId)
            || (typeof _isSyntheticTicketRun === 'function' && _isSyntheticTicketRun(t) && chatState.tasksTicketFilter === ticketId)
        );
        const byId = Object.values(_TASKS_BY_ID || {}).filter(matchTicket);
        const mem = Object.values(_CLI_TASKS_MEM || {}).filter(matchTicket);
        const pool = byId.length ? byId : (mem.length ? mem : Object.values(_TASKS_BY_ID || {}));
        const isLive = (t) => t && (t.status === 'running' || (typeof _taskStatusIsLive === 'function' && _taskStatusIsLive(t.status)));
        task = pool.filter(isLive).pop() || pool[pool.length - 1] || null;
    }
    if (!task) {
        // 面板已打开；没有可高亮的行就停在列表，不再弹「没有对应的后台任务」
        return;
    }

    const rowSel = `.tasks-panel-item[data-task-id="${CSS.escape(task.id)}"]`;
    if (!document.querySelector(rowSel)) {
        // 停在「失败」tab 却点了条成功任务 —— 自动拨回「全部」，
        // 否则输出区显示了内容、左边列表却选不中，看着像错位。
        const allTab = document.querySelector('.tasks-tab[data-filter="all"]');
        if (allTab && !allTab.classList.contains('active')) {
            document.querySelectorAll('.tasks-tab').forEach(b => b.classList.toggle('active', b === allTab));
            await _refreshTasksPanel();
        }
    }

    await _selectTaskItem(task);
    document.querySelector(rowSel)?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
}

// ==================== 日志 → 工单对话 跳转 ====================
// 时间轴和「工单对话」讲的是同一件事的两个视角：时间轴是全量流水（27300 条日志），
// 对话是给人读的叙事（其中 20284 条 + LLM 回复 + 评论）。看时间轴看到一条
// 「ArchitectAgent / architecture_done」，想知道它当时到底说了什么，得自己去对话里
// 按时间翻 —— 这个链接把两边接起来。
//
// 「在不在对话里」由后端标（timeline 的 _chat_anchor，见 tickets.py::_annotate_chat_anchors），
// 前端**不**自己判断 action：那份白名单在 chat.py 里，抄过来就是两份判据各改各的
// （上面「📟 后台记录」踩过一模一样的坑）。后端没标 → 不渲染链接，不留死链。

/** 日志条目上的「↗ 对话」链接；后端没标锚点就不渲染
 *  （图标不用 💬：日志条目右边已经有个 💬 是"评论此记录"，两个 💬 挨着分不清） */
function _chatLinkHtml(controls, log) {
    const anchor = log && log._chat_anchor;
    if (!anchor) return '';
    const tid = log.ticket_id || ticketState.currentTimelineTicketId || '';
    if (!tid) return '';
    return `<span class="log-chat-link" title="在工单对话中查看这条记录"
        ${controls.click(event => { event.stopPropagation(); openChatFromLog(tid,anchor); })}>↗ 对话</span>`;
}

/**
 * 打开该工单的「工单对话」并高亮锚点条目。
 *
 * 面板可能压根没开、或者停在「AI助手」/「群聊」tab 上，也可能开着的是**别的**工单，
 * 三种情况都得先切过去；切过去意味着重新 loadTicketConversations，DOM 是异步铺的，
 * 所以要等锚点出现再滚 —— 固定 setTimeout 在 500 条日志的工单上会赌输
 * （locateInTicketFeed 那个 600ms 就是这么写的，长工单上偶发定位失败）。
 */
async function openChatFromLog(ticketId, anchor) {
    if (!ticketId || !anchor) return;
    if (typeof ticketState.ticketFullscreen !== 'undefined' && ticketState.ticketFullscreen) {
        toggleTicketFullscreen();
    }

    const needSwitch = (chatState.chatCurrentTicketId !== ticketId) || chatState.chatMode !== 'job';
    if (needSwitch) {
        // 标题传空：loadTicketConversations 会用接口返回的 ticket.title 覆盖掉，
        // 传 chatCurrentTicketTitle 反而可能把**上一个**工单的标题带过来闪一下
        selectTicketForChat(ticketId, '');
    } else if (typeof adsShell !== 'undefined' && adsShell.isProjectShell()) {
        adsShell.openRight({ tab: 'chat', ticketId });
    } else if (!chatState.chatPanelOpen) {
        toggleChatPanel();
    }

    const el = await _waitForChatAnchor(anchor, needSwitch ? 4000 : 800);
    if (!el) {
        showToast('工单对话里没找到这条记录', 'warning');
        return;
    }
    el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    el.classList.add('tfc-comment-highlight');
    setTimeout(() => el.classList.remove('tfc-comment-highlight'), 2000);
}

/** 轮询等锚点元素出现（对话是异步渲染的），超时返回 null */
function _waitForChatAnchor(anchor, timeoutMs) {
    const sel = `#chatMessages [data-log-id="${CSS.escape(anchor)}"]`;
    const found = () => document.querySelector(sel);
    if (found()) return Promise.resolve(found());
    return new Promise(resolve => {
        const t0 = Date.now();
        const timer = setInterval(() => {
            const el = found();
            if (el || Date.now() - t0 > timeoutMs) {
                clearInterval(timer);
                resolve(el || null);
            }
        }, 80);
    });
}

/** 日志条目的圆点热区：点一下把这条折成只剩标题行 */
function _logDotHotspot(controls) {
    return `<span class="li-dot" title="折叠/展开这条记录"
        ${controls.click((event, node) => { event.stopPropagation(); toggleLogItemCollapse(node); })}></span>`;
}

/** 折叠/展开单条日志（保留 header，藏掉正文与详情）。 */
function toggleLogItemCollapse(dot) {
    const item = dot && dot.closest('.log-item');
    if (!item) return;
    const collapsed = item.classList.toggle('li-collapsed');
    dot.title = collapsed ? '展开这条记录' : '折叠/展开这条记录';
}

/**
 * blocked / ToolError:agent:* 日志条目底部渲染 AI 诊断入口。
 * - 若抽屉已经有诊断结果：显示"查看诊断 ↑"链接（滚到诊断面板）
 * - 若还没诊断 / 正在诊断中：显示"🩺 触发 AI 诊断"按钮
 */
function _renderDiagnosisLink(controls, log) {
    const action = log.action || '';
    const isBlocked    = action === 'blocked';
    const isAgentError = action.startsWith('ToolError:agent:');
    if (!isBlocked && !isAgentError) return '';
    const tid = log.ticket_id || '';
    if (!tid) return '';

    const hasExplain = document.getElementById('drawerSectionBlocked')
        || document.querySelector('.diagnosis-panel:not(:has(.diagnosis-pending))');
    const label = hasExplain ? '查看阻塞说明 ↑' : '🩺 AI 诊断';
    return `<div class="log-diagnosis-bar">
        <button class="log-diag-btn" ${controls.click(event => { event.stopPropagation(); _triggerOrShowDiagnosis(tid); })}>
            ${label}
        </button>
    </div>`;
}

/** 触发诊断或滚动到已有诊断面板 */
async function _triggerOrShowDiagnosis(ticketId) {
    const diagPanel = document.getElementById('drawerSectionBlocked')
        || document.querySelector('.diagnosis-panel:not(:has(.diagnosis-pending))');
    if (diagPanel) {
        diagPanel.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        diagPanel.classList.add('diagnosis-highlight');
        setTimeout(() => diagPanel.classList.remove('diagnosis-highlight'), 1500);
        return;
    }
    // 没有诊断面板 → 触发诊断
    if (!projectState.currentProjectId) return;
    try {
        showToast('正在触发 AI 诊断…', 'info');
        await api(`/projects/${projectState.currentProjectId}/tickets/${ticketId}/diagnose`, { method: 'POST' });
        showToast('诊断已触发，完成后自动显示', 'success');
    } catch (e) {
        showToast('诊断触发失败: ' + e.message, 'error');
    }
}

/**
 * 生成评论按钮 + 折叠输入框（供所有日志条目渲染函数复用）
 */
function _logCommentWidget(controls, log) {
    const commentBoxId = 'logcmt-' + Math.random().toString(36).slice(2);
    const tid = log.ticket_id || ticketState.currentTimelineTicketId || '';
    const lid = log.id || '';
    return {
        btn: `<button class="log-comment-btn" title="评论此记录" ${controls.click(event => { event.stopPropagation(); toggleLogCommentBox(commentBoxId); })}>💬</button>`,
        box: `<div id="${commentBoxId}" class="log-inline-comment-box" style="display:none;">
            <textarea class="log-inline-comment-input" placeholder="回复这条记录…" rows="2"></textarea>
            <div style="display:flex;gap:6px;justify-content:flex-end;margin-top:4px;">
                <button class="btn-sm" ${controls.click(() => document.getElementById(commentBoxId).style.display='none')}>取消</button>
                <button class="comment-send-btn btn-sm" ${controls.click(() => submitLogComment(tid,lid,commentBoxId))}>发送</button>
            </div>
        </div>`,
    };
}

/** 渲染 REACT 工具调用条目（方案B） */
function _renderReactToolItem(controls, log, detail) {
    const toolName = detail.tool_name || '';
    const argsHint = detail.args_hint || '';
    const dur = detail.duration_ms != null ? `${Math.round(detail.duration_ms)}ms` : '';
    const argsHtml = argsHint ? `<span class="react-tool-args">${escHtml(argsHint)}</span>` : '';
    const durHtml  = dur ? `<span class="react-tool-dur">${dur}</span>` : '';
    const cw = _logCommentWidget(controls, log);
    return `
        <div class="log-item info log-react-tool">
            <span class="react-tool-icon">🔧</span>
            <span class="react-tool-name">${escHtml(toolName)}</span>
            ${argsHtml}
            ${durHtml}
            <span class="log-time">${formatTime(log.created_at)}</span>
            ${cw.btn}
            ${cw.box}
        </div>`;
}

const _TIMELINE_IMAGE_EXT_RE = /\.(png|jpg|jpeg|gif|svg|webp|bmp|ico)$/i;
const _TIMELINE_REPORT_EXT_RE = /\.(md|markdown|yaml|yml|json)$/i;

/** 在主舞台 Tab 打开时间轴上的图片/资产/报告文件（全屏抽屉时自动退回分屏以便看 Tab） */
function openTimelineImageInTab(ticketId, filePath) {
    if (!projectState.currentProjectId || !filePath) return;
    if (typeof ticketState.ticketFullscreen !== 'undefined' && ticketState.ticketFullscreen) {
        toggleTicketFullscreen();
    }
    const cleanPath = String(filePath).replace(/\\/g, '/');
    if (typeof adsShell !== 'undefined' && adsShell.openMain && adsShell.isProjectShell && adsShell.isProjectShell()) {
        adsShell.openMain({ type: 'file', path: cleanPath });
        return;
    }
    if (typeof openRepoFileInTab === 'function') {
        openRepoFileInTab(cleanPath);
    }
}

/** 在主舞台 Web Tab 打开时间轴上的测试/试玩/预览 URL */
function openTimelinePreviewUrl(url, title) {
    if (!url) return;
    if (typeof ticketState.ticketFullscreen !== 'undefined' && ticketState.ticketFullscreen) {
        toggleTicketFullscreen();
    }
    if (typeof adsShell !== 'undefined' && adsShell.openMain && adsShell.isProjectShell && adsShell.isProjectShell()) {
        adsShell.openMain({ type: 'web', url, title: title || '🎮 在线试玩预览' });
        return;
    }
    window.open(url, '_blank', 'noopener');
}

function _projectWantsPlaytest() {
    const traits = _projectTraitsList(projectState.currentProject);
    if (traits.includes('category:video') || traits.includes('pipeline:video')) return false;
    if (traits.includes('pipeline:content') || traits.includes('category:content')) return false;
    return true;
}

/** 渲染测试/验证阶段的结果动作条：在线试玩链接 + 自测检查项明细徽章 */
function _renderTimelineTestBar(controls, item, detail) {
    const d = detail || {};
    const previewUrl = previewHref(item?._preview_url || d.preview_url);
    const parts = [];

    if (previewUrl && _projectWantsPlaytest()) {
        parts.push(`<div class="tl-test-actions">
            <button type="button" class="tl-preview-btn" title="在左侧主工作区标签页直接打开在线试玩 (${escapeHtml(previewUrl)})"
                ${controls.click(event => { event.stopPropagation(); openTimelinePreviewUrl(previewUrl, '🎮 在线试玩'); })}>
                🎮 在线试玩预览 <span class="tl-preview-url">${escHtml(previewUrl)}</span>
            </button>
            <a class="tl-preview-ext" href="${escapeHtml(previewUrl)}" target="_blank" rel="noopener"
                ${controls.click(event => event.stopPropagation())} title="在浏览器新窗口打开 ${escapeHtml(previewUrl)}">↗ 新窗口</a>
        </div>`);
    }

    // 自测检查项明细徽章（来自 detail.self_test.checks 或 skill_step_done.output_summary）
    let checks = [];
    if (d.self_test && Array.isArray(d.self_test.checks) && d.self_test.checks.length) {
        checks = d.self_test.checks;
    } else if (typeof d.output_summary === 'string' && d.output_summary.includes('✓')) {
        d.output_summary.split('\n').forEach(line => {
            const m = line.trim().match(/^([✓✗])\s+([^:：]+)[：:]\s*(.*)$/);
            if (m) {
                checks.push({ passed: m[1] === '✓', name: m[2].trim(), detail: m[3].trim() });
            }
        });
    }
    if (checks.length) {
        const badges = checks.map(ck => {
            const ok = ck.passed !== false;
            return `<span class="tl-check-pill ${ok ? 'ok' : 'fail'}" title="${escHtml((ck.name || '') + ': ' + (ck.detail || ''))}">
                ${ok ? '✓' : '✗'} ${escHtml(ck.name || '')}${ck.detail ? ` <small>${escHtml(ck.detail)}</small>` : ''}
            </span>`;
        }).join('');
        parts.push(`<div class="tl-check-pills">${badges}</div>`);
    }

    return parts.join('');
}

/** 渲染时间轴内联图片/资产缩略图网格（点击在主工作区 Tab 打开） */
function _renderTimelineMediaGrid(controls, imagePaths, ticketId) {
    if (!projectState.currentProjectId || !Array.isArray(imagePaths) || !imagePaths.length) return '';
    const unique = [];
    imagePaths.forEach(p => {
        const s = String(p || '').replace(/\\/g, '/').trim();
        if (s && s.includes('/') && _TIMELINE_IMAGE_EXT_RE.test(s) && !unique.includes(s)) {
            unique.push(s);
        }
    });
    if (!unique.length) return '';
    const cards = unique.slice(0, 8).map(relPath => {
        const shown = relPath.split('/').pop() || relPath;
        const rawUrl = `/api/projects/${encodeURIComponent(projectState.currentProjectId)}/git/file-raw?path=${encodeURIComponent(relPath)}`;
        const isShot = /screenshot|playtest|acceptance|dev_/i.test(relPath);
        const badge = isShot ? '📸 截图' : '🎨 资产';
        return `<div class="tl-media-card" title="点击在标签页打开: ${escHtml(relPath)}"
            ${controls.click(event => { event.stopPropagation(); openTimelineImageInTab(ticketId || '',relPath); })}>
            <div class="tl-media-thumb-wrap">
                <img class="tl-media-thumb" src="${escHtml(rawUrl)}" alt="${escHtml(shown)}" loading="lazy"
                    ${controls.bind({error: (_event, img) => { img.closest('.tl-media-card').style.display = 'none'; }})}>
                <span class="tl-media-badge">${badge}</span>
            </div>
            <div class="tl-media-caption"><span>${escHtml(shown)}</span><span class="tl-media-open-hint">↗ Tab</span></div>
        </div>`;
    }).join('');
    return `<div class="tl-media-grid">${cards}</div>`;
}

/** 产出文件 chip 行（thought_done / complete / skill_step_done 共用）
 *  names: 展示用文件名；paths: 对应完整相对路径（缺省回落到 names）；
 *  total: 实际产出总数（大于展示数时补 "+N 个"）；extraMedia: 额外关联的截图/资产路径。 */
function _renderFileChips(controls, names, paths, ticketId, total, extraMedia = []) {
    const list = (names || []).map(String);
    const fullPaths = paths || [];
    const totalCount = total || list.length;
    const imgPaths = [];

    const chips = list.map((f, i) => {
        const fullPath = String(fullPaths[i] || f).replace(/\\/g, '/');
        const shown = f.includes('/') || f.includes('\\') ? f.replace(/\\/g, '/').split('/').pop() : f;
        const hasPath = fullPath !== shown || fullPath.includes('/');
        const isImg = hasPath && _TIMELINE_IMAGE_EXT_RE.test(fullPath);
        const isReport = hasPath && !isImg && fullPath.startsWith('docs/') && _TIMELINE_REPORT_EXT_RE.test(fullPath);
        if (isImg && !imgPaths.includes(fullPath)) {
            imgPaths.push(fullPath);
        }
        const onClick = event => {
            event.stopPropagation();
            if (!hasPath) showToast('老日志未记录完整路径，请查看产出文件区', 'info');
            else if (isImg || isReport || isVideoFile(fullPath)) openTimelineImageInTab(ticketId, fullPath);
            else showFileDiff(ticketId, fullPath, shown);
        };
        const icon = isImg ? '🖼️' : isVideoFile(fullPath) ? '🎬' : isReport ? '📋' : '📄';
        return `<span class="thought-file-chip${isImg ? ' thought-image-chip' : isReport ? ' thought-report-chip' : ''}" title="${escHtml(fullPath)}" ${controls.click(onClick)}>${icon} ${escHtml(shown)}</span>`;
    }).join('');

    if (Array.isArray(extraMedia)) {
        extraMedia.forEach(m => {
            const mp = String(m || '').replace(/\\/g, '/');
            if (mp && mp.includes('/') && _TIMELINE_IMAGE_EXT_RE.test(mp) && !imgPaths.includes(mp)) {
                imgPaths.push(mp);
            }
        });
    }

    const more = totalCount > list.length
        ? `<span class="thought-file-chip more">+${totalCount - list.length} 个</span>` : '';
    const chipsWrap = chips ? `<div class="thought-files">${chips}${more}</div>` : '';
    const mediaGrid = imgPaths.length ? _renderTimelineMediaGrid(controls, imgPaths, ticketId) : '';
    return `${chipsWrap}${mediaGrid}`;
}

/** 渲染 Agent 步骤打点条目（方案C） */
function _renderSkillStepItem(controls, log, detail) {
    const phase    = detail.phase || (log.action.includes('start') ? 'start' : 'done');
    const isRunning = phase === 'start' && Boolean(log._running);
    const stepName = detail.step_name || detail.message || '';
    const idx      = detail.step_index || 0;
    const total    = detail.step_total || 0;
    const dur      = detail.duration_ms ? `${Math.round(detail.duration_ms)}ms` : '';

    const idxStr  = (idx && total) ? `[${idx}/${total}]` : '';
    const iconHtml = isRunning
        ? `<span class="skill-step-icon skill-step-spinner" title="正在处理">⟳</span>`
        : `<span class="skill-step-icon">${phase === 'start' ? '⏱' : phase === 'error' ? '❌' : '✅'}</span>`;
    const cls     = isRunning ? 'step-start step-running'
                  : phase === 'start' ? 'step-start'
                  : phase === 'error' ? 'step-error' : 'step-done';
    const durHtml = isRunning
        ? `<span class="skill-step-running-badge">进行中…</span>`
        : ((phase === 'done' && dur) ? `<span class="skill-step-dur">${dur}</span>` : '');
    const cw = _logCommentWidget(controls, log);

    // 产出文件 chip：让「✅ 完成」这个勾有依据。
    const files = Array.isArray(detail.files) ? [...detail.files] : [];
    if (Array.isArray(log._report_files)) {
        log._report_files.forEach(rf => {
            if (rf && !files.includes(rf)) files.push(rf);
        });
    }
    const stepMedia = Array.isArray(log._media_paths) ? log._media_paths : [];
    const fileCount = Math.max(detail.file_count != null ? detail.file_count : 0, files.length);
    const noFileStep = /^(拉取重试上下文|读取项目上下文|反思失败根因|自测验证|H5\s*试玩|H5\s*类型检查|自动安装|安装\s*npm)/.test(stepName);
    const stepTestBarHtml = (phase !== 'start') ? _renderTimelineTestBar(controls, log, detail) : '';
    let extraHtml = '';
    if (files.length || stepMedia.length) {
        extraHtml = _renderFileChips(controls, files, files, log.ticket_id || '', fileCount, stepMedia);
    } else if (phase === 'done' && detail.file_count === 0 && !noFileStep && !detail.output_summary && !detail.task_id) {
        extraHtml = `<div class="thought-files"><span class="thought-file-chip more">无产出文件</span></div>`;
    }
    // 失败原因：直接贴出来，不用点进后台日志翻
    const reasonHtml = (phase === 'error' && detail.reason)
        ? `<div class="skill-step-reason">${escHtml(String(detail.reason))}</div>`
        : '';

    const tid = log.ticket_id || ticketState.currentTimelineTicketId || '';
    let taskBtnHtml = _taskLinkHtml(controls, log, '📟 后台任务');
    if (!taskBtnHtml && isRunning && tid) {
        taskBtnHtml = `<span class="log-task-link log-task-btn" title="在后台任务面板查看当前实时执行进度"
            ${controls.click(event => { event.stopPropagation(); openTaskFromLog(tid,log.id); })}>📟 后台任务</span>`;
    }

    return `
        <div class="log-item ${phase === 'error' ? 'error' : 'info'} log-skill-step ${cls}" data-log-id="${escHtml(log.id || '')}" data-action="${escHtml(log.action || '')}">
            ${iconHtml}
            ${idxStr ? `<span class="skill-step-idx">${idxStr}</span>` : ''}
            <span class="skill-step-name">${escHtml(stepName)}</span>
            ${durHtml}
            <span class="skill-step-agent">${escHtml(log.agent_type || 'Agent')}</span>
            ${taskBtnHtml}
            ${_chatLinkHtml(controls, log)}
            <span class="log-time">${formatTime(log.created_at)}</span>
            ${cw.btn}
            ${reasonHtml}
            ${stepTestBarHtml}
            ${extraHtml}
            ${cw.box}
        </div>`;
}

function toggleLogMessage(logId) {
    const el = document.getElementById(logId);
    if (!el) return;
    const preview = el.querySelector('.log-message-preview');
    const link = el.querySelector('.log-expand-link');
    if (!preview || !link) return;
    const isExpanded = preview.classList.contains('expanded');
    if (isExpanded) {
        preview.classList.remove('expanded');
        link.textContent = '展开 ▼';
    } else {
        preview.classList.add('expanded');
        link.textContent = '收起 ▲';
    }
}

export {
    _linkifyTicketIds,
    _openTicketByShortId,
    _renderFileChips,
    _renderTimelineMediaGrid,
    _renderTimelineTestBar,
    loadLogs,
    openChatFromLog,
    openTaskFromLog,
    renderLogItem,
};
