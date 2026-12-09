import { appendLogEntry } from '../agents.js';
import { loadTicketConversations } from '../chat-sessions.js';
import { _TICKET_CMD_REF } from '../chat-thinking.js';
import { appendToTicketFeed } from '../group-chat.js';
import { loadJobLogs } from '../pipeline.js';
import { eventAlert } from '../canvas-graph.js';
import { invalidateCanvasTicket } from '../project-canvas.js';
import { registerProjectEvent } from '../sse.js';
import { chatState, projectState, ticketState } from '../state.js';
import { _loadTicketOpenSpec } from '../ticket-drawer.js';
import { refreshTimeline } from '../timeline.js';

export function initEventsActivity() {
    registerProjectEvent('log_added', (e) => {
        const data = JSON.parse(e.data);
        console.log('[SSE] log_added:', data);
        if (data.ticket_id) {
            if(eventAlert(data))invalidateCanvasTicket(projectState.currentProjectId,data.ticket_id);
            window._TICKET_LIVE_STREAM_BUF = window._TICKET_LIVE_STREAM_BUF || {};
            window._TICKET_STEP_STREAM_ARCHIVE = window._TICKET_STEP_STREAM_ARCHIVE || {};
            if (data.action === 'thought_start' || data.action === 'tool_start') {
                window._TICKET_LIVE_STREAM_BUF[data.ticket_id] = '';
            } else if (data.action === 'skill_step_start') {
                let sd = {};
                try { sd = typeof data.detail === 'string' ? JSON.parse(data.detail) : (data.detail || {}); } catch {}
                const sName = sd.step_name || sd.message || '';
                if (sName) {
                    const prev = window._TICKET_LIVE_STREAM_BUF[data.ticket_id] || '';
                    const hdr = `${prev ? '\n\n' : ''}══ 步骤 [${sd.step_index || '?'}/${sd.total_steps || '?'}] ${sName} ══\n`;
                    window._TICKET_LIVE_STREAM_BUF[data.ticket_id] = prev + hdr;
                }
            } else if (data.action === 'skill_step_done' || data.action === 'skill_step_error') {
                const curBuf = window._TICKET_LIVE_STREAM_BUF[data.ticket_id] || '';
                if (curBuf && data.id) {
                    window._TICKET_STEP_STREAM_ARCHIVE[data.id] = curBuf;
                }
            }
        }
        // thought_done/thought_start 到来时移除同 ticket 的流式卡片
        if (data.ticket_id && (data.action === 'thought_done' || data.action === 'thought_start'
                            || data.action === 'tool_done' || data.action === 'tool_start')) {
            document.getElementById(`ticket-stream-${data.ticket_id}`)?.remove();
            // 若工单聊天面板正在展示该工单，移除流式面板并重载对话
            if ((data.action === 'thought_done' || data.action === 'tool_done') && chatState.chatMode === 'job' && chatState.chatCurrentTicketId === data.ticket_id) {
                document.getElementById('ticket-chat-stream')?.remove();
                document.getElementById(`feed-stream-${data.ticket_id}`)?.remove();
                setTimeout(() => loadTicketConversations(data.ticket_id), 400);
            }
        }
        appendLogEntry(data);
        if (projectState.activeJobId && document.getElementById('pipelineJobLogPanel')?.classList.contains('active')) {
            const reqId = projectState.currentPipelineData?.requirement?.id;
            const isAnalysisJob = (projectState.currentPipelineData?.stages || []).some(
                s => s.key === 'requirement_analysis' && (s.jobs || []).some(j => j.id === projectState.activeJobId)
            );
            if (isAnalysisJob && data.requirement_id && reqId && data.requirement_id === reqId) {
                loadJobLogs(projectState.activeJobId, 'requirement_analysis');
            }
        }
        if (data.ticket_id && data._task_ref) {
            const tid = data.ticket_id;
            (_TICKET_CMD_REF[tid] = _TICKET_CMD_REF[tid] || {})[data.id] = data._task_ref;
        }
        if (data.ticket_id && (data.action === 'command_run'
            || String(data.action || '').startsWith('skill_step_'))) {
            refreshTimeline(data.ticket_id);
        }
        // 实时追加到工单对话 Feed
        if (chatState.chatMode === 'job' && data.ticket_id) {
            appendToTicketFeed(data);
        }
        // OpenSpec 四件套逐件生成完成 → 若该工单抽屉正开着，刷新 OpenSpec 面板
        if (data.ticket_id && data.ticket_id === ticketState.currentTimelineTicketId
            && typeof data.action === 'string' && data.action.startsWith('openspec_')
            && document.getElementById('ticketDrawer')?.classList.contains('active')) {
            if (typeof _loadTicketOpenSpec === 'function') _loadTicketOpenSpec(data.ticket_id);
        }
    });
}
