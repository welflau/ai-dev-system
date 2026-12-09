import { appendLogEntry, showToast } from '../agents.js';
import { _linkifyErrors } from '../chat-files.js';
import { _applyTicketLiveStreamToTasks, _markTicketRunStopped } from '../chat-thinking.js';
import { scrollChatToBottom } from '../commands.js';
import { createRenderActions } from '../dom/list-controls.js';
import { escapeHtml } from '../dom/text.js';
import { _appendCommentToTicketFeed } from '../group-chat.js';
import { loadPipeline } from '../pipeline.js';
import { invalidateCanvasExecution, invalidateCanvasOverview } from '../project-canvas.js';
import { loadRequirementFilter, refreshBoard } from '../projects.js';
import { loadRequirements } from '../requirements.js';
import { _debouncedSSERefresh, registerProjectEvent } from '../sse.js';
import { chatState, projectState, ticketState } from '../state.js';
import {
    _deriveHealthClient, _renderProgressElapsed, _renderProgressHealth,
    _updateProgressActionHint,
} from '../ticket-artifacts.js';
import { openTicketDrawer } from '../ticket-drawer.js';
import { refreshTimeline } from '../timeline.js';

export function initEventsWorkItems() {
    registerProjectEvent('open', () => invalidateCanvasExecution(projectState.currentProjectId));
    for (const type of ['ticket_status_changed','ticket_created','ticket_blocked','ticket_unblocked']) {
        registerProjectEvent(type, e => invalidateCanvasExecution(projectState.currentProjectId, JSON.parse(e.data).ticket_id));
    }
    for (const type of ['requirement_analyzing','requirement_completed','requirement_status_changed']) {
        registerProjectEvent(type, () => invalidateCanvasOverview(projectState.currentProjectId));
    }
    registerProjectEvent('ticket_status_changed', (e) => {
        const data = JSON.parse(e.data);
        console.log('[SSE] ticket_status_changed:', data);
        if (data.to === 'cancelled' || data.to === 'blocked') {
            try { _markTicketRunStopped(data.ticket_id); } catch {}
        } else if (window._TICKET_STOPPED && data.ticket_id) {
            delete window._TICKET_STOPPED[data.ticket_id];
        }
        _debouncedSSERefresh();
        appendLogEntry({id: 'ts-' + Date.now(), agent_type: data.agent || 'Orchestrator', action: 'status_change', from_status: data.from, to_status: data.to, detail: JSON.stringify({message: `工单状态: ${data.from} → ${data.to}`}), level: 'info', created_at: new Date().toISOString(), ticket_id: data.ticket_id});
        // 如果当前打开的是这张工单，刷新时间轴与标题栏状态胶囊
        if (data.ticket_id) {
            if (data.ticket_id === ticketState.currentTimelineTicketId && data.to) {
                window._currentDrawerTicketStatus = data.to;
                if (data.provider_pause && document.getElementById('ticketDrawer')?.classList.contains('active')) {
                    openTicketDrawer(data.ticket_id);
                }
            }
            refreshTimeline(data.ticket_id);
        }
    });
    registerProjectEvent('comment_added', (e) => {
        const data = JSON.parse(e.data);
        console.log('[SSE] comment_added:', data);
        if (data.ticket_id) refreshTimeline(data.ticket_id);
        // 工单对话面板实时追加评论气泡
        if (chatState.chatMode === 'job' && data.ticket_id) {
            _appendCommentToTicketFeed(data);
        }
    });
    registerProjectEvent('requirement_decomposed', (e) => {
        const data = JSON.parse(e.data);
        invalidateCanvasOverview(projectState.currentProjectId);
        console.log('[SSE] requirement_decomposed:', data);
        showToast(`需求已拆分为 ${data.ticket_count} 个工单`, 'success');
        appendLogEntry({id: 'rd-' + Date.now(), agent_type: 'ProductAgent', action: 'decompose', detail: JSON.stringify({message: `需求已拆分为 ${data.ticket_count} 个工单`}), level: 'info', created_at: new Date().toISOString()});
        refreshBoard();
        loadRequirements();
        loadRequirementFilter();
        // 同步刷新 Pipeline
        if (projectState.currentPipelineReqId) loadPipeline(projectState.currentPipelineReqId);
    });
    registerProjectEvent('requirement_completed', (e) => {
        const data = JSON.parse(e.data);
        console.log('[SSE] requirement_completed:', data);
        showToast('需求已全部完成! 🎉', 'success');
        loadRequirements();
        // 追加到操作日志面板（让日志也能看到这个里程碑事件）
        appendLogEntry({
            id:         'req-done-' + Date.now(),
            agent_type: 'Orchestrator',
            action:     'requirement_completed',
            detail:     JSON.stringify({ message: '🎉 需求已全部完成！所有工单测试通过' }),
            level:      'info',
            created_at: new Date().toISOString(),
        });
    });
    registerProjectEvent('ticket_rejected', (e) => {
        const data = JSON.parse(e.data);
        invalidateCanvasExecution(projectState.currentProjectId, data.ticket_id);
        showToast(`工单被打回: ${data.reason || ''}`, 'warning');
        refreshBoard();
    });
    registerProjectEvent('ticket_created', (e) => {
        try {
            const data = JSON.parse(e.data);
            if (data.requirement_id) refreshBoard();
        } catch {}
    });
    registerProjectEvent('ticket_blocked', (e) => {
        const data = JSON.parse(e.data);
        console.warn('[SSE] ticket_blocked:', data);
        const why = ((data.diagnosis && data.diagnosis.symptom) || data.error
            || `${data.agent || ''}.${data.action || ''} 失败`).slice(0, 80);
        showToast(`🚧 工单卡住: ${why}`, 'warning');
        refreshBoard();
        if (data.ticket_id && data.ticket_id === ticketState.currentTimelineTicketId) {
            openTicketDrawer(data.ticket_id);
        }
    });
    registerProjectEvent('ticket_diagnosed', (e) => {
        const data = JSON.parse(e.data);
        console.info('[SSE] ticket_diagnosed:', data);
        const d = data.diagnosis || {};
        const sev = d.severity || 'medium';
        const toastType = sev === 'high' ? 'error' : 'warning';
        showToast(`🩺 诊断完成: ${(d.root_cause || d.symptom || '').slice(0, 60)}`, toastType);
        refreshBoard();
        if (data.ticket_id && (
            data.ticket_id === ticketState.currentTimelineTicketId
            || (typeof chatState.chatCurrentTicketId !== 'undefined' && chatState.chatCurrentTicketId === data.ticket_id)
        )) {
            openTicketDrawer(data.ticket_id);
        }
    });
    registerProjectEvent('ticket_unblocked', (e) => {
        const data = JSON.parse(e.data);
        showToast(`工单已解除 blocked → ${data.to}`, 'success');
        refreshBoard();
    });
    registerProjectEvent('ticket_created', (e) => {
        try {
            const data = JSON.parse(e.data);
            if (data.requirement_id) refreshBoard();
        } catch {}
    });
    registerProjectEvent('ticket_action_progress', (e) => {
        try {
            const data = JSON.parse(e.data);
            if (!data.ticket_id) return;
            const st = ticketState.ticketProgressState;
            if (!st || st.ticketId !== data.ticket_id) return;   // 不是当前 drawer 的工单
            const el = document.getElementById('ticketActionProgress');
            if (!el || el.dataset.ticketId !== data.ticket_id) return;
            // 更新 state
            if (data.latest_log_at) st.lastLogAt = data.latest_log_at;
            // 刷新最新 log
            const logEl = el.querySelector('.progress-latest-log');
            if (logEl && data.latest_log) {
                const render = createRenderActions();
                render.mount(logEl, _linkifyErrors(render, data.latest_log));
            }
            // health 重算
            const now = Date.now();
            const elapsedMs = st.startedAt ? (now - new Date(st.startedAt).getTime()) : null;
            const silenceMs = st.lastLogAt ? (now - new Date(st.lastLogAt).getTime()) : null;
            _renderProgressElapsed(el, elapsedMs, silenceMs);
            _renderProgressHealth(el, _deriveHealthClient(elapsedMs, silenceMs, st.lastLogAt));
        } catch (err) {
            console.warn('[progress SSE] parse failed:', err);
        }
    });
    registerProjectEvent('requirement_analyzing', (e) => {
        const data = JSON.parse(e.data);
        showToast('ProductAgent 正在分析需求...', 'info');
        appendLogEntry({
            agent_type: 'ProductAgent',
            action: 'analyze',
            detail: JSON.stringify({message: `开始分析需求「${data.title || data.id}」`}),
            level: 'info',
            created_at: new Date().toISOString(),
        });
    });
    registerProjectEvent('requirement_created', (e) => {
        const data = JSON.parse(e.data);
        invalidateCanvasOverview(projectState.currentProjectId,data.id);
        loadRequirements();
        loadRequirementFilter();
        appendLogEntry({
            agent_type: 'System',
            action: 'create',
            detail: JSON.stringify({message: `新需求「${data.title}」已创建`}),
            level: 'info',
            created_at: new Date().toISOString(),
        });
    });
    registerProjectEvent('requirement_status_changed', (e) => {
        const data = JSON.parse(e.data);
        console.log('[SSE] requirement_status_changed:', data);
        loadRequirements();
        refreshBoard();
        const statusLabels = {paused: '已暂停', in_progress: '已恢复', cancelled: '已关闭'};
        const label = statusLabels[data.to] || data.to;
        appendLogEntry({
            agent_type: 'ChatAssistant',
            action: 'update_status',
            detail: JSON.stringify({message: `需求「${data.title}」${label}`}),
            level: data.to === 'cancelled' ? 'warn' : 'info',
            created_at: new Date().toISOString(),
        });
    });
    registerProjectEvent('ticket_llm_token', (e) => {
        const data = JSON.parse(e.data);
        if (!data.ticket_id || !data.delta) return;
        if (window._TICKET_STOPPED && window._TICKET_STOPPED[data.ticket_id]) return;
        // 完整累加缓冲（供后台任务面板持续追加，不截断成 280 字）
        window._TICKET_LIVE_STREAM_BUF = window._TICKET_LIVE_STREAM_BUF || {};
        let fullBuf = (window._TICKET_LIVE_STREAM_BUF[data.ticket_id] || '') + data.delta;
        if (fullBuf.length > 150000) {
            fullBuf = '…(早期输出已省略)\n' + fullBuf.slice(-140000);
        }
        window._TICKET_LIVE_STREAM_BUF[data.ticket_id] = fullBuf;
        if (ticketState.ticketProgressState?.ticketId === data.ticket_id) {
            ticketState.ticketProgressState.lastLogAt = new Date().toISOString();
            const liveLog = document.querySelector('#ticketActionProgress .progress-latest-log');
            if (liveLog) {
                const t = fullBuf.replace(/\s+/g, ' ').trim();
                liveLog.textContent = t.length > 180 ? '…' + t.slice(-180) : t;
            }
            const prog = document.getElementById('ticketActionProgress');
            if (prog) {
                prog.style.display = '';
                _renderProgressHealth(prog, 'active');
                _updateProgressActionHint(
                    prog,
                    ticketState.ticketProgressState.currentAction,
                    'active',
                );
            }
        }
    
        const cardId = `ticket-stream-${data.ticket_id}`;
        let card = document.getElementById(cardId);
        if (!card) {
            card = document.createElement('div');
            card.id = cardId;
            card.className = 'log-entry';
            card.style.cssText = 'border-left:2px solid rgba(163,113,247,0.5);padding-left:8px;';
            card.innerHTML = `
                <div style="display:flex;align-items:center;gap:6px;margin-bottom:4px;">
                    <span class="log-agent" style="color:rgba(163,113,247,0.9);">${escapeHtml(data.agent||'Agent')}</span>
                    <span style="font-size:10px;color:var(--text-muted);">思考中…<span class="stream-dots">
                        <span style="animation:blink 1s infinite 0s">.</span>
                        <span style="animation:blink 1s infinite .3s">.</span>
                        <span style="animation:blink 1s infinite .6s">.</span>
                    </span></span>
                </div>
                <div class="stream-text" style="font-size:11px;color:var(--text-muted);white-space:pre-wrap;max-height:100px;overflow:hidden;line-height:1.5;word-break:break-all;"></div>`;
            // 插到日志面板顶部（最新可见）
            const logPanel = document.getElementById('logPanelEntries');
            if (logPanel) logPanel.prepend(card);
        }
        const textEl = card.querySelector('.stream-text');
        if (textEl) {
            textEl.textContent += data.delta;
            // 底部迷你日志条保持最后 280 字可见
            if (textEl.textContent.length > 300) {
                textEl.textContent = '…' + textEl.textContent.slice(-280);
            }
        }
        // 思考流始终写回该工单的 running 合成任务，不要求当前选中它。
        // SkillAgent 一调 gitcommit 就会抢走选中，旧逻辑从此不再追加，后台看起来冻住。
        if (typeof _applyTicketLiveStreamToTasks === 'function') {
            _applyTicketLiveStreamToTasks(data.ticket_id, fullBuf);
        }
        // 若当前查看的是该工单的 feed，也同步更新
        if (chatState.chatMode === 'job' && data.ticket_id) {
            const section = document.getElementById(`ticket-section-${data.ticket_id}`);
            const msgArea = section?.querySelector('.ticket-section-messages');
            if (msgArea) {
                let feedCard = msgArea.querySelector(`#feed-stream-${data.ticket_id}`);
                if (!feedCard) {
                    feedCard = document.createElement('div');
                    feedCard.id = `feed-stream-${data.ticket_id}`;
                    feedCard.className = 'ticket-feed-log-entry';
                    feedCard.style.cssText = 'border-left:2px solid rgba(163,113,247,0.4);padding-left:6px;font-size:11px;color:var(--text-muted);';
                    feedCard.innerHTML = `<span class="log-agent" style="color:rgba(163,113,247,0.8);">${escapeHtml(data.agent||'Agent')}</span> <span>思考中…</span><div class="feed-stream-text" style="white-space:pre-wrap;max-height:80px;overflow:hidden;word-break:break-all;"></div>`;
                    msgArea.appendChild(feedCard);
                }
                const ft = feedCard.querySelector('.feed-stream-text');
                if (ft) {
                    ft.textContent += data.delta;
                    if (ft.textContent.length > 300) ft.textContent = '…' + ft.textContent.slice(-280);
                }
                msgArea.scrollTop = msgArea.scrollHeight;
            }
        }
        // 工单聊天面板（#chatMessages, chatMode==='job'）实时流式思考
        if (chatState.chatMode === 'job' && chatState.chatCurrentTicketId === data.ticket_id) {
            const chatContainer = document.getElementById('chatMessages');
            if (chatContainer) {
                let streamPanel = document.getElementById('ticket-chat-stream');
                if (!streamPanel) {
                    streamPanel = document.createElement('div');
                    streamPanel.id = 'ticket-chat-stream';
                    streamPanel.className = 'crp-rounds-panel';
                    streamPanel.style.marginLeft = '0';
                    const controls = createRenderActions();
                    controls.mount(streamPanel, `
                        <div class="crp-rounds-header">
                            <span class="crp-rounds-icon">✦</span>
                            <span class="crp-rounds-title">${escapeHtml(data.agent||'Agent')} 思考中…</span>
                            <span class="crp-rounds-toggle" ${controls.click(() => streamPanel.classList.toggle('crp-collapsed'))}>∨</span>
                        </div>
                        <div class="crp-rounds-body">
                            <div class="crp-round-group crp-round-running crp-round-expanded">
                                <div class="crp-round-header">
                                    <span class="crp-round-dot"></span>
                                    <span class="crp-round-reasoning crp-round-reasoning-placeholder"></span>
                                </div>
                                <div class="crp-round-body">
                                    <div class="crp-round-thinking stream-think-text" style="padding:6px 14px;font-size:11px;color:var(--text-muted);white-space:pre-wrap;word-break:break-word;max-height:300px;overflow-y:auto;"></div>
                                </div>
                            </div>
                        </div>`);
                    chatContainer.appendChild(streamPanel);
                    scrollChatToBottom();
                }
                const thinkEl = streamPanel.querySelector('.stream-think-text');
                if (thinkEl) {
                    const delta = String(data.delta || '');
                    const isStatusHdr = /调用模型/.test(delta) && delta.length < 80;
                    if (isStatusHdr && thinkEl.textContent.includes(delta.trim())) {
                        // 同一句「调用模型」占位不叠多行
                    } else {
                        thinkEl.textContent += data.delta;
                    }
                    const reasonEl = streamPanel.querySelector('.crp-round-reasoning');
                    if (reasonEl) {
                        reasonEl.textContent = thinkEl.textContent.replace(/\n+/g, ' ').slice(-80);
                        reasonEl.classList.remove('crp-round-reasoning-placeholder');
                    }
                    scrollChatToBottom();
                }
            }
        }
    });
}
