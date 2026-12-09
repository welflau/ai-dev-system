import { appendLogEntry, showToast } from '../agents.js';
import { appendMcpActionCard } from '../automation.js';
import { _chatThinkingAppend, _extractCliToolName, _updateCliThinkingStep } from '../chat-compose.js';
import { _CLI_TASKS_MEM, _cliTaskRegister, _cliTaskUpdate, _renderCliTaskOutput } from '../chat-thinking.js';
import { escHtml } from '../dom/text.js';
import { showLLMConfigModal, switchAICfgTab } from '../model-settings.js';
import { _onAgentAlert, _onPermissionRequest } from '../observability.js';
import { registerProjectEvent } from '../sse.js';
import { chatState } from '../state.js';

export function initEventsChatAgents() {
    registerProjectEvent('agent_working', (e) => {
        const data = JSON.parse(e.data);
        console.log('[SSE] agent_working:', data);
        // agent_working 事件也追加到日志面板（作为实时动态）
        appendLogEntry({
            agent_type: data.agent,
            action: data.action,
            detail: JSON.stringify({message: `${data.agent} 正在执行 ${data.action}${data.ticket_id ? ' (工单 ' + data.ticket_id.slice(-6) + ')' : ''}${data.requirement_id ? ' (需求 ' + data.requirement_id.slice(-6) + ')' : ''}`}),
            level: 'info',
            created_at: new Date().toISOString(),
        });
    });
    registerProjectEvent('lightai_auth_error', (e) => {
        try {
            const data = JSON.parse(e.data);
            showToast(`⚠️ ${data.message || 'LightAI 生图 Key 失效'}`, 'error');
            if (typeof showLLMConfigModal === 'function') {
                showLLMConfigModal().then(() => switchAICfgTab('lightai'));
            }
        } catch {}
    });
    registerProjectEvent('chat_mcp_action', (e) => {
        try {
            const data = JSON.parse(e.data);
            const action = data.action;
            if (!action) return;
            // 后端先落库再推送：msg_id / _message_id 一并带上
            const mid = data.msg_id || action._message_id || '';
            if (mid) action._message_id = mid;
            if (chatState.chatSending) {
                // 流式回复进行中：缓存卡片，流结束后追加到 AI 文字后面
                chatState.pendingMcpCards.push(action);
            } else {
                appendMcpActionCard(action);
            }
        } catch (err) {
            console.warn('[SSE] chat_mcp_action parse failed:', err);
        }
    });
    registerProjectEvent('chat_mcp_action_id', (e) => {
        try {
            const data = JSON.parse(e.data);
            if (!data.msg_id) return;
            // 1) 先绑到尚未落盘的 pending 缓存（流式中最常见）
            const title = (data.title || '').trim();
            let bound = false;
            for (let i = chatState.pendingMcpCards.length - 1; i >= 0; i--) {
                const a = chatState.pendingMcpCards[i];
                if (a._message_id) continue;
                if (title && (a.title || '').trim() !== title) continue;
                if (data.action_type && a.type && a.type !== data.action_type) continue;
                a._message_id = data.msg_id;
                bound = true;
                break;
            }
            if (bound) return;
            // 2) 再绑到 DOM 上缺 messageId 的确认卡
            const cards = document.querySelectorAll('#chatMessages [data-title]');
            for (let i = cards.length - 1; i >= 0; i--) {
                const card = cards[i];
                if (card.dataset.messageId) continue;
                if (title && (card.dataset.title || '').trim() !== title) continue;
                card.dataset.messageId = data.msg_id;
                break;
            }
        } catch (err) {
            console.warn('[SSE] chat_mcp_action_id parse failed:', err);
        }
    });
    registerProjectEvent('agent_working', (e) => {
        const data = JSON.parse(e.data);
        if (data.bug_id) {
            const agentLabels = { DevAgent:'🔧 DevAgent 修复中', TestAgent:'🧪 TestAgent 测试中' };
            const card = document.querySelector(`.bug-card[data-bug-id="${data.bug_id}"]`);
            if (card) {
                let progressEl = card.querySelector('.bug-progress');
                if (!progressEl) {
                    progressEl = document.createElement('div');
                    progressEl.className = 'bug-progress';
                    card.querySelector('.bug-card-actions')?.before(progressEl);
                }
                progressEl.innerHTML = `<span class="bug-progress-text">⏳ ${agentLabels[data.agent] || data.agent + ' 处理中'}</span>`;
            }
        }
    });
    registerProjectEvent('chat_thinking_log', (e) => {
        const data = JSON.parse(e.data);
        _chatThinkingAppend(data);
    });
    registerProjectEvent('assistant_nudge', (e) => {
        const data = JSON.parse(e.data);
        // 在聊天面板底部显示淡色提示，点击可展开
        const container = document.getElementById('chatMessages');
        if (!container) return;
        const existing = container.querySelector('.chat-nudge');
        if (existing) existing.remove(); // 每次只保留最新一条
        const nudge = document.createElement('div');
        nudge.className = 'chat-nudge';
        nudge.innerHTML = `<span class="chat-nudge-icon">💡</span>
            <span class="chat-nudge-text">${escHtml(data.message || '')}</span>`;
        container.appendChild(nudge);
        // 8s 后自动淡出
        setTimeout(() => nudge.classList.add('chat-nudge-fade'), 8000);
        setTimeout(() => nudge.remove(), 9000);
    });
    registerProjectEvent('permission_request', (e) => {
        const data = JSON.parse(e.data);
        console.log('[SSE] permission_request:', data);
        _onPermissionRequest(data);
    });
    registerProjectEvent('agent_alert', (e) => {
        const data = JSON.parse(e.data);
        console.warn('[SSE] agent_alert:', data);
        _onAgentAlert(data);
    });
    registerProjectEvent('cli_task_start', (e) => {
        const d = JSON.parse(e.data);
        _cliTaskRegister(d.task_id, d.title, d.tool || 'run_command', 'running');
        // 同步到聊天思考面板（AI 回复进行中时）
        if (chatState.chatSending) {
            _chatThinkingAppend({
                step: 'start',
                tool: _extractCliToolName(d.tool || d.title || 'run_command'),
                args_hint: d.title || '',
                task_id: d.task_id,
            });
        }
    });
    registerProjectEvent('cli_task_line', (e) => {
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
    registerProjectEvent('cli_task_done', (e) => {
        const d = JSON.parse(e.data);
        const t = _CLI_TASKS_MEM[d.task_id];
        _cliTaskUpdate(d.task_id, d.status, t?.output || '', (d.duration_s || 0) * 1000);
        // 同步更新聊天思考面板的对应步骤
        if (chatState.chatSending) {
            _updateCliThinkingStep(d.task_id, d.status, d.duration_s);
        }
    });
}
