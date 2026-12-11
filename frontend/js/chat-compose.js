import { showToast, updateProjRepoName } from './agents.js';
import { api, originalApi, requestRaw } from './api.js';
import { appendMcpActionCard } from './automation.js';
import {
    _rememberChatInput, _snapshotChatAttachments, copyChatBubble, doConfirmSaveDoc, extractPathFromGitMsg,
    formatAssistantChatContent, formatChatContent, generatedToolImages, openChatImageViewer, openRepoFileFromChat, openTicketInChat,
    saveChatBubbleToFile, saveChatBubbleToRepo,
} from './chat-files.js';
import { _nextCardId, _saveGlobalChatToStorage, renderChatDocPreviews, renderChatImagePreviews } from './chat-panel.js';
import { syncChatSessionInfo } from './chat-session-info.js';
import {
    appendToolStep, decorateToolStep, groupSavedToolSteps, refreshActivityGroup, settleUnconfirmedTools,
    toolFailed, toolResultToggle, tracePanelHeader, traceRoundHeader, setTracePanelOpen,
} from './chat-tool-groups.js';
import {
    _refreshHistoryRunningState, _selectedMaterialIds, _sendChatStreaming,
    _sessionMaterialPickerHtml, _updateChatPanelSessionTitle, collectBubbleImage,
    refreshSessionMaterials,
} from './chat-sessions.js';
import {
    _CLI_TASKS_MEM, _cliSessionBegin, _formatToolResult, _jumpToCliTask,
    _settleRunningSessionCliTasks,
} from './chat-thinking.js';
import { _AGENT_MENTION_MAP, _morphTypingToAgent, autoResizeChatInput, scrollChatToBottom } from './commands.js';
import { doConfirmBug } from './delivery.js';
import { createRenderActions } from './dom/list-controls.js';
import { escHtml, escapeHtml } from './dom/text.js';
import { _ensureGroupSession, _sendGroupBoardStreaming, toggleForceNewTopic } from './group-chat.js';
import { _buildAssistantAvatar, showAgentLlmConfigModal } from './model-settings.js';
import { _chatLoadStale, _chatLoadStart, showProjectDetail, switchTab } from './navigation.js';
import { renderErrorAlertCard } from './observability.js';
import { invalidateCanvasOverview } from './project-canvas.js';
import { loadProjects, refreshBoard } from './projects.js';
import { loadRequirements } from './requirements.js';
import { chatState, projectState, ticketState } from './state.js';
import {
    patchActionState, renderActionStateSummary, renderCIBuildDiagnosisCard,
    renderGenerateImageCard, renderGenerateVideoCard, renderIcebreakCard, renderUEFrameworkCard,
    runAutoNextAfterProjectCreated,
} from './ticket-artifacts.js';
import { openTicketDrawer } from './ticket-drawer.js';
import { _TOOL_LABELS } from './tool-labels.js';
import { formatTime, loadRepoPage } from './workspace-files.js';

// ==================== 思考面板（通用模块）====================
/**
 * createThinkingContext(msgContainer)
 * 通用工厂：任何聊天容器（主面板/分屏格）都能创建自己的思考上下文，
 * 不依赖全局 DOM 选择器，完全独立。
 *
 * 返回 { begin, append, finish } 三个方法，对应面板生命周期。
 */
/** 从 CLI task title 提取工具名（"ToolSearch: xxx" → "ToolSearch"，"mcp__ads__foo" → "foo"） */
function _extractCliToolName(titleOrTool) {
    if (!titleOrTool) return 'run_command';
    // "ToolSearch: ..." → ToolSearch
    const colonIdx = titleOrTool.indexOf(':');
    if (colonIdx > 0 && colonIdx < 30) return titleOrTool.slice(0, colonIdx).trim();
    // "mcp__ads_data__confirm_direct_ticket" → confirm_direct_ticket
    const mcp = titleOrTool.match(/mcp__[\w]+__(.+)/);
    if (mcp) return mcp[1];
    // DeferExecuteTool → DeferExecuteTool
    return titleOrTool.split(' ')[0] || 'tool';
}

/** 更新聊天思考面板里指定 task_id 的步骤为完成态 */
function _updateCliThinkingStep(taskId, status, durationS) {
    const panel = document.querySelector('.chat-tool-trace-flat');
    if (!panel) return;
    const stepEl = panel.querySelector(`.ctp-step[data-task-id="${taskId}"]`);
    if (!stepEl) return;
    stepEl.classList.remove('ctp-step-running');
    stepEl.classList.add(status === 'failed' ? 'ctp-step-error' : 'ctp-step-done');
    const statusEl = stepEl.querySelector('.ctp-step-status');
    if (statusEl) {
        const dur = durationS ? ` (${Math.round(durationS * 1000)}ms)` : '';
        statusEl.textContent = status === 'failed' ? `✗${dur}` : `✓${dur}`;
    }
    refreshActivityGroup(stepEl.closest('.chat-activity-group'));
}

function createThinkingContext(msgContainer) {
    const controls = createRenderActions();
    let panel = null;
    let steps = [];
    let startTime = 0;

    return {
        begin() {
            panel = null;
            steps = [];
            startTime = Date.now();
        },

        append(data) {
            if (!panel) {
                // 找锚点：优先 #chatTyping（在 msgContainer 内或其父），
                // 其次 ._streaming 气泡（同容器内），
                // 最后直接追加到 msgContainer 末尾
                const scope = msgContainer || document.getElementById('chatMessages');
                const typing = scope?.querySelector('#chatTyping')
                             || document.getElementById('chatTyping');
                const streamMsg = scope?.querySelector('.chat-msg.assistant._streaming')
                                || document.querySelector('.chat-msg.assistant._streaming');

                panel = document.createElement('div');
                panel.className = 'crp-rounds-panel chat-tool-trace-flat';
                controls.mount(panel, `
                    ${tracePanelHeader(controls, '执行中…', true)}
                    <div class="crp-rounds-body">
                        <div class="crp-round-group crp-round-expanded">
                            ${traceRoundHeader(controls, null, { open: true })}
                            <div class="crp-round-body"></div>
                        </div>
                    </div>`);

                if (typing) {
                    typing.parentNode.insertBefore(panel, typing);
                } else if (streamMsg) {
                    streamMsg.parentNode.insertBefore(panel, streamMsg);
                } else if (scope) {
                    scope.appendChild(panel);
                } else {
                    return; // 找不到容器，放弃
                }
            }

            const body = panel.querySelector('.crp-round-body');
            const toolLabel = _TOOL_LABELS[data.tool] || `🔧 ${data.tool}`;

            if (data.step === 'start') {
                const taskId  = data.task_id || '';
                // 序号：取当前对话组内的位置（与后台任务面板 # 编号对应）
                const taskSeq = taskId ? (() => {
                    const curKey = chatState.cliCurrentSession?.key || '';
                    const sessionTasks = Object.values(_CLI_TASKS_MEM)
                        .filter(t => (t.session_key || '') === curKey)
                        .sort((a,b) => (a.created_at||'').localeCompare(b.created_at||''));
                    const idx = sessionTasks.findIndex(t => t.id === taskId);
                    return idx >= 0 ? idx + 1 : 0;
                })() : 0;
                const stepNum = taskSeq || (steps.length + 1);
                const jumpBtn = taskId
                    ? `<span class="ctp-step-jump" title="跳转到后台任务 #${stepNum}" ${controls.click(event => { event.stopPropagation(); _jumpToCliTask(taskId); })}>↗</span>`
                    : '';
                const seqBadge = `<span class="ctp-step-seq">${stepNum}</span>`;
                const step = document.createElement('div');
                step.className = 'ctp-step ctp-step-running';
                step.dataset.tool = data.tool;
                step.dataset.taskId = taskId;
                controls.mount(step, `
                    <div class="ctp-step-row1">
                        ${seqBadge}
                        <span class="ctp-step-dot"></span>
                        <span class="ctp-step-label">${escHtml(toolLabel)}</span>
                        <span class="ctp-step-status">…</span>
                        ${jumpBtn}
                    </div>
                    ${data.args_hint ? `<div class="ctp-step-row2">${escHtml(data.args_hint)}</div>` : ''}`);
                decorateToolStep(step, data.tool, data.input);
                appendToolStep(body, step);
                steps.push({ tool: data.tool, el: step, taskId });
            } else {
                const existing = steps.find(s => s.el.classList.contains('ctp-step-running') &&
                    (data.task_id ? s.taskId === data.task_id : s.tool === data.tool));
                if (existing?.el) {
                    existing.el.classList.remove('ctp-step-running');
                    const failed = toolFailed(data);
                    existing.el.classList.add(failed ? 'ctp-step-error' : 'ctp-step-done');
                    const statusEl = existing.el.querySelector('.ctp-step-status');
                    if (statusEl) {
                        const dur = data.duration_ms > 0 ? ` (${data.duration_ms}ms)` : '';
                        statusEl.textContent = `${failed ? '✗' : '✓'} ${(data.summary || data.error || '').slice(0, 80)}${dur}`;
                    }
                    refreshActivityGroup(existing.el.closest('.chat-activity-group'));
                }
            }
            body.scrollTop = body.scrollHeight;
        },

        finish() {
            if (!panel) return;
            const stepCount = steps.length;
            const elapsed = startTime ? ((Date.now() - startTime) / 1000).toFixed(1) + 's' : '';
            const title = panel.querySelector('.crp-rounds-title');
            if (title) title.textContent = stepCount > 0
                ? `${stepCount} 步${elapsed ? ' · ' + elapsed : ''}`
                : '无执行记录';
            settleUnconfirmedTools(panel);
            setTracePanelOpen(panel, false);
            panel = null;
            steps = [];
        },
    };
}

// ── 全局默认实例（主面板使用，保持向后兼容）──────────────────────────
const _globalThinking = createThinkingContext(null);

function _chatThinkingBegin() { _globalThinking.begin(); }
function _chatThinkingAppend(data) { _globalThinking.append(data); }
function _chatThinkingFinish() { _globalThinking.finish(); }

/**
 * 发送聊天消息
 */
async function sendChatMessage() {
    const controls = createRenderActions();
    const input = document.getElementById('chatInput');
    const message = input?.value.trim() || '';

    // 发送前将内容存入历史（守卫之前执行，所有模式均保存）；附件一起记下，上键回溯时捞回
    _rememberChatInput(message, _snapshotChatAttachments());

    if (chatState.chatSending || (chatState.chatMode !== 'global' && chatState.chatMode !== 'group')) return;

    // 新一轮对话开始，创建任务分组
    _cliSessionBegin(message);

    const images = [...chatState.chatPendingImages];
    const docs = [...chatState.chatPendingDocs];
    for (const doc of docs) {
        const key = doc.filename || doc.path;
        if (key) chatState.chatSentDocs[key] = { text: doc.text || '', path: doc.path || '', kbId: doc.kbId || '' };
    }

    let fullMessage = message;
    for (const doc of docs) {
        const docLabel = doc.path || doc.filename;
        if (doc.text) {
            fullMessage += `\n\n【附件：${docLabel}】\n${doc.text}`;
        } else if (docLabel) {
            fullMessage += `\n\n【附件路径：${docLabel}】`;
        }
    }

    if (!fullMessage.trim() && images.length === 0) return;

    _chatSendStartedAt = Date.now();
    _chatLastUserText = fullMessage || message;

    const owner = Symbol('chat send');
    const ownsPanel = () => chatState.activeSend === owner;
    chatState.activeSend = owner;
    chatState.chatSending = true;
    _refreshHistoryRunningState();  // 历史面板若已打开，更新 Running 状态
    const sendBtn = document.getElementById('chatSendBtn');
    sendBtn.disabled = true;
    input.value = '';
    autoResizeChatInput();

    // 清空图片和文档预览区
    chatState.chatPendingImages = [];
    chatState.chatPendingDocs = [];
    renderChatImagePreviews();
    renderChatDocPreviews();

    // 移除欢迎消息
    const welcome = document.querySelector('.chat-welcome');
    if (welcome) welcome.remove();

    // 添加用户消息气泡（含图片）— 气泡显示原始消息（不含文档全文），文档名用标签代替
    const bubbleMessage = message + (docs.length > 0 ? '\n' + docs.map(d => `📎 ${d.filename}`).join(' ') : '');
    appendChatBubble('user', bubbleMessage, null, null, images);
    scrollChatToBottom();
    if ((images && images.length) || (docs && docs.length)) refreshSessionMaterials();

    // 重置思考面板（每次发消息前清空）
    _chatThinkingBegin();

    // 添加加载动画（根据模式放入正确容器）
    const typingEl = document.createElement('div');
    typingEl.className = 'chat-msg assistant';
    typingEl.id = 'chatTyping';
    // 群聊模式用群聊头像（👥）+ 文字提示（正在干什么），避免只有三个点不知道在等什么
    const _isGroupTyping = chatState.chatMode === 'group';
    const _typingAvatar = _isGroupTyping
        ? `<div class="chat-msg-avatar" style="background:#d2a8ff20;border:1.5px solid #d2a8ff40;color:var(--ads-c-d2a8ff);font-size:16px;">👥</div>`
        : _buildAssistantAvatar(controls);
    const _typingBody = _isGroupTyping
        ? `<div class="chat-msg-bubble" style="display:inline-flex;align-items:center;gap:8px;">
                <div class="chat-typing">
                    <div class="chat-typing-dot"></div>
                    <div class="chat-typing-dot"></div>
                    <div class="chat-typing-dot"></div>
                </div>
                <span id="chatTypingText" style="font-size:12px;color:var(--text-muted);">正在准备…</span>
            </div>`
        : `<div class="chat-msg-bubble" style="display:inline-block;">
                <div class="chat-typing">
                    <div class="chat-typing-dot"></div>
                    <div class="chat-typing-dot"></div>
                    <div class="chat-typing-dot"></div>
                </div>
            </div>`;
    controls.mount(typingEl, `
        ${_typingAvatar}
        <div class="chat-msg-content">
            ${_typingBody}
            <div id="chatThinkingLog" style="display:none; margin-top:4px; max-height:80px; overflow-y:auto; font-size:10px; line-height:1.5; color:var(--text-muted); background:var(--bg); border:1px solid var(--border); border-radius:4px; padding:4px 8px; font-family:monospace;"></div>
        </div>
    `);
    const typingContainer = chatState.chatMode === 'group'
        ? (document.getElementById('groupChatMessages') || document.getElementById('chatMessages'))
        : document.getElementById('chatMessages');
    typingContainer.appendChild(typingEl);
    scrollChatToBottom();

    // 更新群聊打字气泡的文字提示（告诉用户此刻在等什么）
    const _setChatTypingText = (t) => {
        const el = document.getElementById('chatTypingText');
        if (el) el.textContent = t;
    };

    // 全局聊天已改为流式（/chat/stream），无需单独的 thinking-stream SSE

    try {
        // 构建历史（只取最近 20 条），清除末尾孤立的 user 消息（abort 留下的，API 要求交替）
        const _rawHistory = chatState.chatHistory.slice(-20);
        const historyToSend = (() => {
            const h = [..._rawHistory];
            // 去掉末尾连续的 user 消息（每轮最多保留最后一条 user，等待 assistant 回复）
            while (h.length > 1 && h[h.length - 1].role === 'user' && h[h.length - 2].role === 'user') {
                h.splice(h.length - 2, 1);
            }
            return h;
        })();

        let resp;
        if (chatState.chatMode === 'group' && projectState.currentProjectId) {
            // 群聊模式 — 解析 @mention 决定目标 Agent
            const mentionMatch = fullMessage.match(/@(DevAgent|TestAgent|OrchestratorAgent|ChatAssistant)/i);
            const targetAgent = mentionMatch
                ? mentionMatch[1].charAt(0).toUpperCase() + mentionMatch[1].slice(1)
                : null;
            // 规范化大小写
            const agentMap = {'devagent':'DevAgent','testagent':'TestAgent','orchestratoragent':'OrchestratorAgent','chatassistant':'ChatAssistant'};
            const resolvedAgent = targetAgent ? (agentMap[targetAgent.toLowerCase()] || targetAgent) : null;

            if (chatState.groupBoardMode) {
                // 黑板群聊：所有消息（含 @点名）都走 PM 会议流，Agent 能读到黑板/纪要上下文
                document.getElementById('chatTyping')?.remove();   // 交给 PM 思考指示器，不等会话创建
                const _gsid = await _ensureGroupSession();
                if (!ownsPanel()) return;
                const _forceNew = chatState.forceNewTopicNext;
                if (_forceNew) toggleForceNewTopic();   // 用完即复位
                await _sendGroupBoardStreaming(`/projects/${projectState.currentProjectId}/chat/group/board`, {
                    message: fullMessage,
                    images: images.length > 0 ? images : undefined,
                    chat_session_id: _gsid,
                    mode: 'pm',
                    force_ask_agent: resolvedAgent || undefined,
                    force_new_topic: _forceNew || undefined,
                });
            } else if (resolvedAgent) {
                // 有 @mention — 只叫指定 Agent（非黑板模式，无会议上下文）
                _setChatTypingText(`正在等待 ${resolvedAgent} 回复…`);
                resp = await originalApi(`/projects/${projectState.currentProjectId}/chat/group`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        message: fullMessage,
                        agent: resolvedAgent,
                        history: historyToSend,
                        images: images.length > 0 ? images : undefined,
                    }),
                });
                if (!ownsPanel()) return;
                document.getElementById('chatTyping')?.remove();
                chatState.chatHistory.push({ role: 'user', content: _buildUserHistoryContent(fullMessage, images) });
                chatState.chatHistory.push({ role: 'assistant', content: resp.reply });
                appendGroupAgentBubble(resp.agent, resp.emoji, resp.color, resp.reply);
                scrollChatToBottom();
            } else {
                // 无 @mention — 所有 Agent 都参与讨论
                _setChatTypingText('正在召集所有 Agent 发言…');
                resp = await originalApi(`/projects/${projectState.currentProjectId}/chat/group/all`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            message: fullMessage,
                            history: historyToSend,
                            images: images.length > 0 ? images : undefined,
                        }),
                    });
                    if (!ownsPanel()) return;
                    document.getElementById('chatTyping')?.remove();
                    chatState.chatHistory.push({ role: 'user', content: _buildUserHistoryContent(fullMessage, images) });
                    // 逐个显示每个 Agent 的回复，带小延迟营造依次发言感
                    if (resp.replies && resp.replies.length > 0) {
                        const lastReply = resp.replies[resp.replies.length - 1];
                        chatState.chatHistory.push({ role: 'assistant', content: lastReply.reply });
                        resp.replies.forEach((r, idx) => {
                            setTimeout(() => {
                                if (!ownsPanel()) return;
                                appendGroupAgentBubble(r.agent, r.emoji, r.color, r.reply);
                                scrollChatToBottom();
                            }, idx * 400);
                        });
                    }
            }
        } else {
            // 在等待会话创建前绑定目标项目、工单和请求参数。
            const projectId = projectState.currentProjectId;
            const mention = fullMessage.match(/@(DevAgent|TestAgent|OrchestratorAgent|ChatAssistant)\b/i);
            const agent = mention ? (_AGENT_MENTION_MAP[mention[1].toLowerCase()] || mention[1]) : undefined;
            if (agent) _morphTypingToAgent(agent);
            resp = await _sendChatStreaming(projectId ? `/projects/${projectId}/chat/stream` : '/chat/stream', {
                message: fullMessage, agent,
                history: !projectId && !agent ? historyToSend : undefined,
                images: images.length ? images : undefined,
                msg_group_key: chatState.cliCurrentSession?.key || undefined,
                ticket_id: projectId ? (chatState.chatCurrentTicketId || ticketState.currentTimelineTicketId || undefined) : undefined,
            });
        }

        if (!ownsPanel()) return;
        if (chatState.chatMode !== 'group' && !resp?._handled) {
        // 思考完成，折叠面板（流式路径已在流中折叠，非流式才在此处折叠）
        if (!resp || !resp._streamed) _chatThinkingFinish();
        // 移除加载动画（流式路径已提前移除，此处为非流式兜底）
        document.getElementById('chatTyping')?.remove();

        const reply = resp.reply || '(无回复)';
        const action = resp.action || null;
        const actions = resp.actions || [];

        // 更新历史（图片用多模态 blocks 保存，后续追问时 AI 仍知道有图）
        // abort 时只保留用户消息，不把中止的回复推入历史（否则下轮 LLM 会续写中止内容）
        chatState.chatHistory.push({ role: 'user', content: _buildUserHistoryContent(fullMessage, images) });
        if (!resp._aborted) {
            chatState.chatHistory.push({ role: 'assistant', content: reply });
        }

        // 流式路径气泡已在流中渲染，非流式才调 appendChatBubble
        if (!resp._streamed) {
            appendChatBubble('assistant', reply, null, action, [], actions);
        }
        scrollChatToBottom();

        // 全局聊天持久化到 localStorage（刷新后可恢复）
        if (!projectState.currentProjectId) _saveGlobalChatToStorage();

        // 项目创建成功（全局模式）
        if (action && action.type === 'project_created') {
            showToast(`项目「${action.name}」已创建`, 'success');
            // 延迟刷新项目列表并跳转
            setTimeout(() => {
                if (!ownsPanel()) return;
                if (action.project_id) {
                    showProjectDetail(action.project_id);
                    // v0.19.1 对话一键流：若后端带了 auto_next 信号，跳转后自动触发下一步
                    if (action.auto_next && typeof runAutoNextAfterProjectCreated === 'function') {
                        runAutoNextAfterProjectCreated(action.project_id, action.auto_next);
                    }
                } else {
                    loadProjects();
                }
            }, 1000);
        }

        if (action && action.type === 'open_project' && action.project_id) {
            showProjectDetail(action.project_id);
        }
        if (action && action.type === 'switch_project' && action.project_id) {
            showProjectDetail(action.project_id);
        }

        // 如果创建了需求，刷新需求列表
        if (action && action.type === 'requirement_created') {
            invalidateCanvasOverview(projectState.currentProjectId,action.requirement_id);
            showToast(`需求「${action.title}」已创建`, 'success');
            // 延迟刷新，避免 UI 卡顿
            setTimeout(() => {
                if (typeof loadRequirements === 'function') loadRequirements();
                if (typeof refreshBoard === 'function') refreshBoard();
            }, 500);
        }

        // 需求状态管理操作
        if (action && action.type === 'requirement_paused') {
            showToast(`需求「${action.title}」已暂停`, 'warning');
            setTimeout(() => {
                if (typeof loadRequirements === 'function') loadRequirements();
                if (typeof refreshBoard === 'function') refreshBoard();
            }, 500);
        }
        if (action && action.type === 'requirement_resumed') {
            showToast(`需求「${action.title}」已恢复执行`, 'success');
            setTimeout(() => {
                if (typeof loadRequirements === 'function') loadRequirements();
                if (typeof refreshBoard === 'function') refreshBoard();
            }, 500);
        }
        if (action && action.type === 'requirement_closed') {
            showToast(`需求「${action.title}」已关闭`, 'info');
            setTimeout(() => {
                if (typeof loadRequirements === 'function') loadRequirements();
                if (typeof refreshBoard === 'function') refreshBoard();
            }, 500);
        }
        if (action && action.type === 'document_generated') {
            showToast(`文档「${action.title || action.path}」已生成`, 'success');
            refreshSessionMaterials();
        }
        if ((images && images.length) || (docs && docs.length)) refreshSessionMaterials();

        // 文档保存确认卡片：项目内聊天 + 有附件时，AI 回复后追加
        if (projectState.currentProjectId && docs.length > 0) {
            // 检测同名文件，给每个文件标记去重序号
            const nameCount = {};
            for (const doc of docs) {
                nameCount[doc.filename] = (nameCount[doc.filename] || 0) + 1;
            }
            const nameSeen = {};
            for (const doc of docs) {
                nameSeen[doc.filename] = (nameSeen[doc.filename] || 0) + 1;
                const dupIdx = nameCount[doc.filename] > 1 ? nameSeen[doc.filename] : 1;
                appendChatBubble('assistant', '', null, {
                    type: '_save_to_docs',
                    filename: doc.filename,
                    text: doc.text,
                    _dupIdx: dupIdx,
                });
            }
            scrollChatToBottom();
        }
        } // end if (chatMode !== 'group')

    } catch (e) {
        if (!ownsPanel()) return;
        document.getElementById('chatTyping')?.remove();
        // e 可能是 Error 对象或普通对象，统一转成字符串
        let errMsg = '';
        if (e instanceof Error) {
            errMsg = e.message;
        } else if (typeof e === 'string') {
            errMsg = e;
        } else {
            errMsg = JSON.stringify(e);
        }
        appendChatBubble('assistant', `⚠️ 请求失败: ${errMsg}\n\n请检查 LLM 是否已配置。`);
        scrollChatToBottom();
    } finally {
        if (ownsPanel()) await _finishChatSend(input, sendBtn);
    }
}

async function _finishChatSend(input, sendBtn) {
    chatState.chatSending = false;
    chatState.streamAbortController = null;
    _settleRunningSessionCliTasks();
    _refreshHistoryRunningState();  // 更新 Running → 消失
    // 首条消息后服务端会自动起标题（_update_session_title_if_needed），强制刷一次头部小字
    _updateChatPanelSessionTitle(projectState.currentChatSessionId, true);
    syncChatSessionInfo(true);
    sendBtn.disabled = false;
    input.focus();
    // 关闭全局聊天思考日志 SSE
    if (projectState.thinkingESrc) { projectState.thinkingESrc.close(); projectState.thinkingESrc = null; }
    // 流结束：flush 缓存的 MCP 确认卡片（追加到 AI 文字后面，保证可见）
    // 与流式 ActionEvent 去重：同 title 已有确认卡则跳过
    if (chatState.pendingMcpCards.length > 0) {
        const existingTitles = new Set(
            [...document.querySelectorAll('#chatMessages .chat-confirm-card[data-title]')]
                .map(el => (el.dataset.title || '').trim())
                .filter(Boolean)
        );
        chatState.pendingMcpCards.splice(0).forEach(a => {
            const t = (a.title || '').trim();
            if (t && existingTitles.has(t)) return;
            appendMcpActionCard(a);
            if (t) existingTitles.add(t);
        });
        scrollChatToBottom();
    }
    // CLI 模式：mcp-action 已落库但 SSE 可能丢 → 仅补回「本轮」最近 1 张 pending 卡
    // （禁止扫全会话，否则会把历史地图/移动等旧草稿一次性刷出来）
    try {
        await _recoverPendingConfirmCards({
            sinceTs: (typeof _chatSendStartedAt === 'number' ? _chatSendStartedAt : Date.now()) - 8000,
            maxRecover: 1,
            userHint: (typeof _chatLastUserText === 'string' ? _chatLastUserText : ''),
        });
    } catch (e) {
        console.warn('[chat] recover confirm cards failed', e);
    }
}

/** 本轮发送起点（供确认卡恢复窗口使用） */
let _chatSendStartedAt = 0;
let _chatLastUserText = '';

/**
 * 从当前会话 DB 补回未展示的 pending 确认卡（SSE 丢失时的兜底）。
 * 严格限制：只看 sinceTs 之后、最多 maxRecover 张；优先 title 命中本轮用户话术。
 */
async function _recoverPendingConfirmCards(opts = {}) {
    if (!projectState.currentProjectId || !projectState.currentChatSessionId) return;
    if (chatState.chatSending || chatState.streamAbortController) return;

    const sinceTs = typeof opts.sinceTs === 'number' ? opts.sinceTs : (Date.now() - 2 * 60 * 1000);
    const maxRecover = Math.max(1, Math.min(2, opts.maxRecover ?? 1));
    const userHint = (opts.userHint || '').trim();

    // 本轮若流式/MCP 已插入过确认卡，不再扫库
    const existingEls = [...document.querySelectorAll('#chatMessages .chat-confirm-card[data-title]')];
    const existing = new Set(existingEls.map(el => (el.dataset.title || '').trim()).filter(Boolean));
    // 刚插入过卡（距发送窗口内）则跳过
    if (existingEls.length > 0 && existing.size > 0) {
        // 若已有卡，仍允许补「本轮 hint 命中且尚未展示」的一张；否则直接返回避免刷旧卡
        if (!userHint) return;
    }

    const tok = _chatLoadStart();
    const sid = projectState.currentChatSessionId;
    const data = await api(
        `/projects/${projectState.currentProjectId}/chat/sessions/${sid}/messages?limit=200`
    );
    if (_chatLoadStale(tok) || sid !== projectState.currentChatSessionId) return;
    const msgs = data.messages || data || [];
    if (!Array.isArray(msgs) || !msgs.length) return;

    const candidates = [];
    for (let i = msgs.length - 1; i >= 0; i--) {
        const msg = msgs[i];
        if (msg.role !== 'assistant') continue;
        if (msg.action_state && msg.action_state !== 'pending') continue;
        const created = msg.created_at ? Date.parse(msg.created_at) : NaN;
        if (!isNaN(created) && created < sinceTs) continue;

        let action = null;
        if (msg.action_data) {
            try {
                action = typeof msg.action_data === 'string'
                    ? JSON.parse(msg.action_data) : msg.action_data;
            } catch { action = null; }
        }
        if (!action?.type || !String(action.type).startsWith('confirm_')) continue;
        const t = (action.title || '').trim();
        if (t && existing.has(t)) continue;

        let score = 0;
        if (userHint && t && userHint.includes(t.slice(0, Math.min(8, t.length)))) score += 10;
        if (userHint && t) {
            // 简单重叠：用户话里的关键词出现在 title
            const hits = userHint.split(/[\s，。、]+/).filter(w => w.length >= 2 && t.includes(w));
            score += hits.length * 3;
        }
        if (action.type === 'confirm_requirement') score += 1; // 略优先需求卡
        candidates.push({ msg, action, score, created: isNaN(created) ? 0 : created });
    }

    if (!candidates.length) return;
    candidates.sort((a, b) => (b.score - a.score) || (b.created - a.created));

    // 有用户话术时：只补「明显相关」的卡；无关历史草稿（地图/移动）一律不补
    if (userHint && candidates[0].score < 3) return;

    let added = 0;
    for (const cand of candidates) {
        if (added >= maxRecover) break;
        if (userHint && cand.score < 3) continue;
        const { msg, action } = cand;
        const t = (action.title || '').trim();
        action._message_id = msg.id;
        action._state = msg.action_state || 'pending';
        appendMcpActionCard(action);
        if (t) existing.add(t);
        added++;
    }
    if (added) {
        console.log('[chat] recovered pending confirm cards:', added);
        scrollChatToBottom();
    }
}


/**
 * 追加聊天气泡
 */
/**
 * 构建存入 chatHistory 的用户消息 content。
 * 有图片时用多模态 blocks（后端 _compress_history 会把旧轮图片压缩为 [image] 占位），
 * 这样后续追问时 AI 仍能在历史里看到"这条消息带过图片"。
 */
function _buildUserHistoryContent(text, images) {
    if (!images || images.length === 0) return text;
    const blocks = images.map(url => {
        try {
            const [header, b64] = url.split(',', 2);
            const mediaType = header.split(';')[0].split(':')[1] || 'image/jpeg';
            return { type: 'image', source: { type: 'base64', media_type: mediaType, data: b64 } };
        } catch (e) { return null; }
    }).filter(Boolean);
    if (text) blocks.push({ type: 'text', text });
    return blocks.length > 0 ? blocks : text;
}

/**
 * 根据 action.type 路由到正确的卡片 HTML 构建器。
 * _sendChatStreaming 流结束时使用此函数，避免所有 action type 都走单条需求卡片。
 */
function _buildAnyActionCardHtml(controls, action) {
    if (!action) return '';
    const t = action.type;
    if (t === 'confirm_requirement' || t === 'confirm_bug') {
        return _buildConfirmCardHtml(controls, action);
    }
    if (t === 'confirm_direct_ticket') {
        return _buildConfirmDirectTicketCardHtml(controls, action);
    }
    if (t === 'confirm_requirements_batch') {
        return _buildBatchRequirementsCardHtml(controls, action);
    }
    if (t === 'confirm_project') {
        _renderConfirmProjectCard(action);
        return '__rendered__';
    }
    if (t === 'propose_icebreak') {
        return renderIcebreakCard(controls, action);
    }
    if (t === 'error_alert') {
        return renderErrorAlertCard(controls, action);
    }
    if (t === 'generate_video') {
        return renderGenerateVideoCard(controls, action);
    }
    return '';
}

/** 确认创建项目卡：Traits 行（含重新识别按钮） */
function _buildConfirmProjectTraitsRowHtml(controls, cardId, traitsArr, detectedTraits) {
    const refreshBtn = `<button type="button" class="btn btn-xs btn-outline confirm-traits-refresh"
        ${controls.click(() => refreshConfirmProjectTraits(cardId))} title="重新扫描本地目录识别 traits">🔄 重新识别</button>`;
    const chips = (traitsArr || []).map(t =>
        `<code class="mcp-tool-tag" style="background:rgba(163,113,247,0.1); border-color:rgba(163,113,247,0.4);">${escHtml(t)}</code>`
    ).join('');
    let hint = '';
    if (!(traitsArr || []).length && Array.isArray(detectedTraits) && detectedTraits.length) {
        const top = detectedTraits.slice(0, 5).map(t =>
            `<div style="font-size:10px;color:var(--text-muted);margin-top:2px;">· ${escHtml(t.trait)} (${Math.round((t.confidence || 0) * 100)}%) ${escHtml(t.evidence || '')}</div>`
        ).join('');
        hint = `<div style="margin-top:4px;">${top}${detectedTraits.length > 5 ? '<div style="font-size:10px;color:var(--text-muted);">…</div>' : ''}</div>`;
    }
    if ((traitsArr || []).length) {
        return `<div id="traitsRow_${cardId}" class="confirm-req-meta" style="margin-top:6px; display:flex; flex-wrap:wrap; align-items:center; gap:4px 6px;">
            <span style="flex:0 0 auto;">🏷 Traits:</span>
            ${chips}
            ${refreshBtn}
        </div>`;
    }
    return `<div id="traitsRow_${cardId}" class="confirm-req-meta" style="margin-top:6px;">
        <div style="display:flex; flex-wrap:wrap; align-items:center; gap:6px;">
            <span style="color:var(--warning); font-size:11px;">⚠️ 未识别到 traits</span>
            ${refreshBtn}
        </div>
        ${hint}
    </div>`;
}

function _traitsFromScanResult(scan) {
    let traits = scan?.traits || [];
    if (!traits.length && Array.isArray(scan?.detected_traits) && scan.detected_traits.length) {
        traits = [...new Set(
            scan.detected_traits.filter(t => (t.confidence || 0) >= 0.5).map(t => t.trait)
        )];
    }
    return traits;
}

function _applyConfirmProjectTraits(card, scan) {
    if (!card || !scan) return [];
    const traits = _traitsFromScanResult(scan);
    card.dataset.traits = JSON.stringify(traits);
    if (scan.suggested_preset) card.dataset.presetId = scan.suggested_preset;
    if (scan.tech_stack) card.dataset.techStack = scan.tech_stack;
    const row = document.getElementById(`traitsRow_${card.id}`);
    if (row) {
        const controls = createRenderActions();
        controls.replace(row, _buildConfirmProjectTraitsRowHtml(controls, card.id, traits, scan.detected_traits || []));
    }
    return traits;
}

/** 重新扫描本地目录，刷新 confirm_project 卡上的 traits 与预计组装预览 */
async function refreshConfirmProjectTraits(cardId) {
    const card = document.getElementById(cardId);
    if (!card || card.dataset.scanningTraits === '1') return;
    const path = (card.dataset.localRepoPath || '').trim();
    if (!path) {
        showToast('无本地路径，无法识别 traits', 'warning');
        return;
    }
    card.dataset.scanningTraits = '1';
    const btn = card.querySelector('.confirm-traits-refresh');
    const btnOrig = btn ? btn.innerHTML : '';
    if (btn) {
        btn.disabled = true;
        btn.textContent = '识别中…';
    }
    try {
        const scan = await api('/projects/scan-directory', { method: 'POST', body: { path } });
        if (scan.already_exists) {
            showToast(`项目已存在：${scan.project_name || scan.project_id}`, 'info');
            return;
        }
        const traits = _applyConfirmProjectTraits(card, scan);
        await loadProjectAssemblyPreview(cardId, traits);
        showToast(
            traits.length ? `已识别 ${traits.length} 个 traits` : '仍未识别到 traits，可创建后在项目设置手动补充',
            traits.length ? 'success' : 'warning'
        );
    } catch (e) {
        showToast(`traits 识别失败: ${e.message}`, 'error');
    } finally {
        card.dataset.scanningTraits = '0';
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = btnOrig || '🔄 重新识别';
        }
    }
}

/** 折叠简版项目确认卡：详情默认收起，首次展开才加载预计组装预览（省 API + 不撑屏） */
function _toggleProjectCardDetail(cardId) {
    const detail = document.getElementById(`projDetail_${cardId}`);
    const btn = document.getElementById(`projDetailBtn_${cardId}`);
    if (!detail) return;
    const opening = detail.style.display === 'none';
    detail.style.display = opening ? '' : 'none';
    if (btn) btn.textContent = opening ? '▲ 收起详情' : '🔎 查看详情';
    const card = document.getElementById(cardId);
    if (opening && card && card.dataset.previewLoaded !== '1') {
        card.dataset.previewLoaded = '1';
        let traits = [];
        try { traits = JSON.parse(card.dataset.traits || '[]'); } catch { traits = []; }
        setTimeout(() => loadProjectAssemblyPreview(cardId, traits), 30);
        setTimeout(() => updateProjRepoName(cardId), 40);
    }
}

/** 流式结束后直接渲染 confirm_project 卡片（带 setTimeout 副作用）*/
function _renderConfirmProjectCard(action) {
    const controls = createRenderActions();
    // 找到最后一个 assistant 消息气泡的 .chat-msg-content（优先流式 wrapper，排除仅含 typing 的占位）
    const msgs = [...document.querySelectorAll('#chatMessages .chat-msg.assistant .chat-msg-content')]
        .filter(el => el.id !== 'chatTyping' && !el.closest('#chatTyping'));
    let contentEl = msgs.length ? msgs[msgs.length - 1] : null;
    if (!contentEl) {
        const container = document.getElementById('chatMessages');
        if (!container) return false;
        const bubble = document.createElement('div');
        bubble.className = 'chat-msg assistant';
        controls.mount(bubble, `
            ${_buildAssistantAvatar(controls)}
            <div class="chat-msg-content">
                <div class="chat-msg-time"></div>
            </div>`);
        container.appendChild(bubble);
        contentEl = bubble.querySelector('.chat-msg-content');
    }
    if (!contentEl) return false;

    const safeId = _nextCardId('proj_confirm');
    const traitsArr = Array.isArray(action.traits) ? action.traits : [];
    const traitsJsonAttr = escapeHtml(JSON.stringify(traitsArr));
    const extraPathsAttr = escapeHtml(JSON.stringify(action.extra_paths || []));
    const mode = action.mode || 'auto';
    const isManual = mode === 'manual';

    // Pack 选择区
    const recommendedPacks = Array.isArray(action.recommended_packs) ? action.recommended_packs : [];
    const packsJsonAttr = escapeHtml(JSON.stringify(recommendedPacks));
    const packsHtml = recommendedPacks.length ? `
        <div class="confirm-req-meta" style="margin-top:10px;">
            <div style="font-size:12px; margin-bottom:6px; color:var(--text-muted);">⚙️ ConfigPack（CLI 配置，可取消勾选）</div>
            <div id="packList_${safeId}">
                ${recommendedPacks.map(p => `
                <label style="display:flex; align-items:flex-start; gap:6px; padding:4px 0; cursor:pointer; font-size:12px;">
                    <input type="checkbox" name="pack_${safeId}" value="${escHtml(p.name)}" ${p.selected !== false ? 'checked' : ''}
                           style="margin-top:2px; flex-shrink:0; accent-color:var(--accent);">
                    <div>
                        <span style="font-weight:600; color:var(--text);">${escHtml(p.display_name || p.name)}</span>
                        <span style="color:var(--text-muted); margin-left:4px;">${escHtml(p.description || '')}</span>
                        <div style="margin-top:2px;">${(p.contains||[]).map(c=>`<code class="mcp-tool-tag" style="font-size:10px;">${escHtml(c)}</code>`).join('')}</div>
                    </div>
                </label>`).join('')}
            </div>
        </div>` : '';

    const traitChips = _buildConfirmProjectTraitsRowHtml(controls,
        safeId,
        traitsArr,
        action.detected_traits || action.scan_result?.detected_traits || []
    );
    const presetBadge = action.preset_id
        ? `<div class="confirm-req-meta" style="font-size:11px; color:var(--text-muted);">📦 Preset: ${escHtml(action.preset_id)}</div>`
        : '';

    // 多路径展示
    const extraPaths = action.extra_paths || [];
    const pathsHtml = extraPaths.length ? `
        <div class="confirm-req-meta" style="margin-top:6px;">
            <div style="margin-bottom:4px; font-size:11px; color:var(--text-muted);">📁 检测到的路径：</div>
            ${extraPaths.map(p => `
                <div style="font-size:11px; padding:2px 0; display:flex; gap:6px; align-items:center;">
                    <code style="background:var(--bg-elevated); padding:1px 5px; border-radius:3px; flex:1; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="${escHtml(p.path)}">${escHtml(p.path)}</code>
                    <span class="mcp-tool-tag" style="flex-shrink:0; ${p.vcs==='git'?'background:rgba(72,187,120,0.1);border-color:rgba(72,187,120,0.4);':p.vcs==='p4'?'background:rgba(246,173,85,0.1);border-color:rgba(246,173,85,0.4);':''}">${escHtml(p.vcs||'none')}</span>
                    ${p.auto_detected ? '<span style="font-size:10px;color:var(--text-muted);">自动识别</span>' : ''}
                    ${!p.writable ? '<span style="font-size:10px;color:var(--warning);">只读</span>' : ''}
                </div>`).join('')}
        </div>` : '';

    // P4 信息
    const p4Html = action.p4_info ? `
        <div class="confirm-req-meta" style="font-size:11px; color:var(--text-muted);">
            🔑 P4 Client: ${escHtml(action.p4_info.client || '')} · ${escHtml(action.p4_info.server || '')}
        </div>` : '';

    // 引擎路径警告
    const engineWarning = action.engine_path_warning ? `
        <div class="confirm-req-meta" style="color:var(--warning);font-size:11px;">⚠️ ${escHtml(action.engine_path_warning)}</div>` : '';

    // 模式选择器
    const modeHtml = `
        <div class="confirm-req-meta" style="margin-top:8px; display:flex; align-items:center; gap:8px;">
            <span style="font-size:12px;">运行模式：</span>
            <label style="font-size:12px; cursor:pointer; display:flex; align-items:center; gap:4px;">
                <input type="radio" name="mode_${safeId}" value="manual" ${isManual ? 'checked' : ''}> 手动挡（直接对话修改，不自动提交）
            </label>
            <label style="font-size:12px; cursor:pointer; display:flex; align-items:center; gap:4px;">
                <input type="radio" name="mode_${safeId}" value="auto" ${!isManual ? 'checked' : ''}> 自动挡（工单流转 + 自动提交）
            </label>
        </div>`;

    const cardHtml = `
        <div class="chat-action-card chat-confirm-card chat-confirm-project-card" id="${safeId}"
             data-name="${escHtml(action.name || '')}"
             data-description="${escHtml(action.description || '')}"
             data-tech-stack="${escHtml(action.tech_stack || '')}"
             data-git-remote-url="${escHtml(action.git_remote_url || '')}"
             data-local-repo-path="${escHtml(action.local_repo_path || '')}"
             data-traits="${traitsJsonAttr}"
             data-extra-paths="${extraPathsAttr}"
             data-packs="${packsJsonAttr}"
             data-preset-id="${escHtml(action.preset_id || '')}"
             data-mode="${escHtml(mode)}"
             data-message-id="${escHtml(action._message_id || '')}"
             style="border-left-color: ${isManual ? 'var(--warning)' : 'var(--accent)'};">
            <div class="action-title">${isManual ? '📂 检测到本地项目，是否创建？' : '📦 识别到新建项目意图，是否创建？'}</div>
            <div class="action-detail">
                <div class="confirm-proj-name-row">
                    <label class="confirm-proj-name-label">项目名称</label>
                    <input type="text" class="confirm-proj-name-input" id="projName_${safeId}"
                           value="${escHtml(action.name || '')}" placeholder="输入项目名称"
                           ${controls.bind({input: () => updateProjRepoName(safeId)})}>
                </div>
                ${action.local_repo_path ? `<div class="confirm-req-meta">本地路径：<code>${escHtml(action.local_repo_path)}</code></div>` : `<div class="confirm-req-meta" style="color:var(--text-muted);font-size:11px;" id="confirmProjDefaultPath_${safeId}">本地路径：自动生成（加载中…）</div>`}
            </div>
            <!-- 折叠详情：默认收起，点「查看详情」展开 -->
            <div class="action-detail" id="projDetail_${safeId}" style="display:none;">
                <div class="confirm-proj-repo-hint" id="projRepoHint_${safeId}"></div>
                ${action.description ? `<div class="confirm-req-desc">${escHtml(action.description)}</div>` : ''}
                ${action.git_remote_url ? `<div class="confirm-req-meta">Git 仓库：<code>${escHtml(action.git_remote_url)}</code></div>` : ''}
                ${action.tech_stack ? `<div class="confirm-req-meta">技术栈：${escHtml(action.tech_stack)}</div>` : ''}
                ${p4Html}${pathsHtml}${engineWarning}${traitChips}${presetBadge}${modeHtml}${packsHtml}
                <div id="preview_${safeId}" style="margin-top:10px; padding:10px; background:var(--bg); border-radius:6px; font-size:12px;">
                    <div style="color:var(--text-muted);">🔄 预计组装...</div>
                </div>
            </div>
            <div class="confirm-req-btns">
                <button class="btn btn-sm btn-primary" ${controls.click(() => doConfirmProject(safeId))}>✅ 确认创建</button>
                <button class="btn btn-sm" ${controls.click(() => doCancelProject(safeId))}>✗ 取消</button>
                <button class="btn btn-sm" id="projDetailBtn_${safeId}" ${controls.click(() => _toggleProjectCardDetail(safeId))}>🔎 查看详情</button>
            </div>
        </div>`;

    const timeEl = contentEl.querySelector('.chat-msg-time');
    controls.insert(contentEl, cardHtml, timeEl);

    setTimeout(() => updateProjRepoName(safeId), 80);
    if (!action.local_repo_path) {
        setTimeout(async () => {
            const el = document.getElementById(`confirmProjDefaultPath_${safeId}`);
            if (!el) return;
            try {
                const d = await api('/system/settings/projects_default_dir');
                const dir = d.value || 'backend/projects/';
                const safeName = (action.name || '').replace(/[<>:"/\\|?*]/g, '-');
                el.innerHTML = `本地路径：<code>${escapeHtml(dir + '\\' + safeName)}</code>`;
            } catch (_) { el.textContent = '本地路径：自动生成到 backend/projects/'; }
        }, 100);
    }
    scrollChatToBottom();
    return true;
}

/** 构建批量需求卡片 HTML */
function _buildBatchRequirementsCardHtml(controls, action) {
    const safeId = _nextCardId('req_batch');
    const reqs = Array.isArray(action.requirements) ? action.requirements : [];
    const priorityLabel = {'critical':'🔴 紧急','high':'🟠 高','medium':'🟡 中','low':'🟢 低'};
    const rowsHtml = reqs.map((r, i) => `
        <label class="req-batch-row" style="display:flex;align-items:flex-start;gap:8px;padding:6px 4px;border-bottom:1px solid var(--border);cursor:pointer;">
            <input type="checkbox" checked data-idx="${i}"
                   style="margin-top:3px;flex-shrink:0;accent-color:var(--primary);">
            <div style="flex:1;min-width:0;">
                <div style="font-weight:600;font-size:12px;color:var(--text);">${escapeHtml(r.title || '')}</div>
                ${r.description ? `<div style="font-size:11px;color:var(--text-muted);margin-top:2px;">${escapeHtml(r.description.slice(0,120))}${r.description.length > 120 ? '…' : ''}</div>` : ''}
            </div>
            <span style="flex-shrink:0;font-size:11px;">${priorityLabel[r.priority] || r.priority || '🟡 中'}</span>
        </label>`).join('');
    const reqsJson = escapeHtml(JSON.stringify(reqs));
    // setTimeout 注册 checkbox 监听（插入 DOM 后触发）
    setTimeout(() => {
        const card = document.getElementById(safeId);
        if (!card) return;
        card.querySelectorAll('input[type=checkbox]').forEach(cb => {
            cb.addEventListener('change', () => {
                const n = card.querySelectorAll('input[type=checkbox]:checked').length;
                const el = document.getElementById(`${safeId}_count`);
                if (el) el.textContent = n;
            });
        });
    }, 50);
    return `
        <div class="chat-action-card chat-confirm-card" id="${safeId}"
             data-requirements="${reqsJson}" style="border-left-color:var(--primary);">
            <div class="action-title">📋 识别到 ${reqs.length} 条需求，勾选后批量创建${action.summary ? `：${escapeHtml(action.summary)}` : ''}</div>
            <div class="action-detail" style="margin:8px 0;max-height:320px;overflow-y:auto;">${rowsHtml}</div>
            <div style="font-size:11px;color:var(--text-muted);margin-bottom:6px;">已勾选 <span id="${safeId}_count">${reqs.length}</span> / ${reqs.length} 条</div>
            <div class="confirm-req-btns">
                <button class="btn btn-sm btn-primary" ${controls.click(() => doConfirmRequirementsBatch(safeId))}>⏸ 创建为暂停状态（手动开始）</button>
                <button class="btn btn-sm" ${controls.click(() => doCancelRequirement(safeId))}>✗ 取消</button>
            </div>
        </div>`;
}

/** 构建直接工单确认卡片 */
function _buildConfirmDirectTicketCardHtml(controls, action) {
    const safeId = _nextCardId('ticket_confirm');
    const typeLabel = {'feature':'功能','bugfix':'修复','refactor':'重构','test':'测试','doc':'文档'}[action.ticket_type] || action.ticket_type || '功能';
    const startLabel = {
        'pending':                  '完整流程（规划→架构→开发）',
        'architecture_done':        '跳过规划架构，直接开发',
        'development_in_progress':  '立即开始开发',
    }[action.start_from] || action.start_from || '完整流程';

    const msgId = action._message_id ? ` data-message-id="${escapeHtml(action._message_id)}"` : '';
    const isExecuted = action._state && action._state !== 'pending';

    if (isExecuted) {
        const tid = action._result?.ticket_id || action.ticket_id || '';
        if (action._state === 'executed') {
            return `<div class="chat-action-card" style="border-left-color:var(--success)">
                <div class="action-title">✅ 工单已创建</div>
                <div class="action-detail">
                    ${action.title ? `<strong>${escapeHtml(action.title)}</strong>` : ''}
                    ${tid ? `<div class="confirm-req-btns" style="margin-top:10px;">
                        <button class="btn btn-sm btn-primary" ${controls.click(() => openTicketInChat(tid))}>👁 查看工单</button>
                    </div>` : `<div style="margin-top:8px;"><span class="action-link" ${controls.click(() => switchTab('board'))}>查看看板 →</span></div>`}
                </div>
            </div>`;
        }
        return `<div class="chat-action-card" style="border-left-color:var(--text-muted);opacity:.6">
            <div class="action-title">✗ 已取消</div>
            ${action.title ? `<div class="action-detail"><strong>${escapeHtml(action.title)}</strong></div>` : ''}
        </div>`;
    }

    return `
    <div class="chat-action-card" id="${safeId}"
         data-title="${escapeHtml(action.title||'')}"
         data-description="${escapeHtml(action.description||'')}"
         data-ticket-type="${escapeHtml(action.ticket_type||'feature')}"
         data-start-from="${escapeHtml(action.start_from||'pending')}"
         ${msgId}>
        <div class="action-title">🎫 新工单草稿</div>
        <div class="action-detail">
            <div style="font-size:14px;font-weight:600;margin-bottom:6px;">${escapeHtml(action.title||'')}</div>
            ${action.description ? `<div style="font-size:13px;color:var(--text-secondary);margin-bottom:8px;white-space:pre-wrap;">${escapeHtml(action.description)}</div>` : ''}
            <div style="display:flex;gap:8px;flex-wrap:wrap;font-size:12px;color:var(--text-muted);">
                <span>类型: <strong>${typeLabel}</strong></span>
                <span>·</span>
                <span>执行起点: <strong>${startLabel}</strong></span>
            </div>
        </div>
        <div style="margin-top:8px;font-size:12px;color:var(--text-muted);">确认后系统会直接创建工单并加入执行队列。</div>
        ${_sessionMaterialPickerHtml()}
        <div class="confirm-req-btns" style="margin-top:10px;display:flex;gap:8px;">
            <button class="btn btn-sm btn-primary" ${controls.click(() => doConfirmDirectTicket(safeId))}>🎫 确认创建工单</button>
            <button class="btn btn-sm" ${controls.click(() => doCancelDirectTicket(safeId))}>✗ 取消</button>
        </div>
    </div>`;
}

// Compare what the operator saw with the current ticket, including options absent from old chat cards.
function videoGateSnapshot(gate) {
    return JSON.stringify([gate._message_id || '', gate.work_slug || '', gate.gate || '',
        gate.title || '', gate.summary || '', gate.preview_paths || [],
        (gate.preview_urls || []).map(item => [item.path, item.url]), gate.public_url || '',
        gate.reuse_source || '', gate.reconcile_jobs || [], gate.can_finish_trial === true]);
}

function _buildConfirmVideoGateCardHtml(controls, action) {
    const safeId = _nextCardId('video_gate');
    const jobs = action.reconcile_jobs || [];
    const decide = intent => doConfirmVideoGate(safeId, action, intent);
    const paths = Array.isArray(action.preview_paths) ? action.preview_paths : [];
    const pid = action.project_id || '';
    const items = Array.isArray(action.preview_urls) && action.preview_urls.length
        ? action.preview_urls
        : paths.map((p) => {
            const rel = String(p || '');
            const url = pid
                ? `/api/projects/${encodeURIComponent(pid)}/git/file-raw?path=${encodeURIComponent(rel)}`
                : '';
            return { path: rel, url };
        });
    const previews = items.map((item) => {
        const rel = String(item.path || '');
        const src = String(item.url || action.public_url || '');
        const lower = (rel + ' ' + src).toLowerCase();
        if (src && (lower.includes('.mp4') || lower.includes('.webm'))) {
            return `<video controls preload="metadata" style="max-width:100%;margin-top:8px;" src="${escapeHtml(src)}"></video>
                    <div class="confirm-req-meta"><code>${escapeHtml(rel)}</code></div>`;
        }
        if (src && (lower.includes('.png') || lower.includes('.jpg') || lower.includes('.jpeg') || lower.includes('.webp'))) {
            return `<img style="max-width:100%;margin-top:8px;" src="${escapeHtml(src)}" alt="">
                    <div class="confirm-req-meta"><code>${escapeHtml(rel)}</code></div>`;
        }
        if (src && (lower.includes('.wav') || lower.includes('.mp3'))) {
            return `<audio controls style="width:100%;margin-top:8px;" src="${escapeHtml(src)}"></audio>
                    <div class="confirm-req-meta"><code>${escapeHtml(rel)}</code></div>`;
        }
        const openFile = rel
            ? `${controls.click(event => { event.stopPropagation(); if (typeof openRepoFileFromChat==='function') openRepoFileFromChat(rel); })}`
            : '';
        return `<div class="confirm-req-meta"><code class="chat-file-link" data-file-path="${escapeHtml(rel)}" ${openFile} style="cursor:pointer;">${escapeHtml(rel)}</code></div>`;
    }).join('');
    return `
        <div class="chat-action-card chat-confirm-card" id="${safeId}"
             data-ticket-id="${escapeHtml(action.ticket_id || '')}"
             data-project-id="${escapeHtml(pid)}"
             data-work-slug="${escapeHtml(action.work_slug || '')}"
             data-reconcile-jobs="${escapeHtml((action.reconcile_jobs || []).join('、'))}"
             data-preview-paths="${escapeHtml(JSON.stringify(paths))}"
             data-message-id="${escapeHtml(action._message_id || '')}"
             style="border-left-color: var(--accent);">
            <div class="action-title">🎬 ${escapeHtml(action.title || '确认视频产物')}</div>
            <div class="action-detail">
                ${action.summary ? `<div class="confirm-req-desc">${escapeHtml(action.summary)}</div>` : ''}
                ${action.work_slug ? `<div class="confirm-req-meta">工作包：<code>works/${escapeHtml(action.work_slug)}/</code></div>` : ''}
                ${previews}
            </div>
            ${action._state && action._state !== 'pending'
                ? `<div class="confirm-req-meta">${action._state === 'executed' ? '已确认' : '已处理'}</div>`
                : `${jobs.length ? `<div class="video-gate-review" hidden>
                    <strong>核查供应商记录</strong>
                    <div>ADS 任务：<code>${escapeHtml(jobs.join('、'))}</code></div>
                    ${action.reuse_source ? `<div>来源工单：<code>${escapeHtml(action.reuse_source)}</code></div>` : ''}
                    <p>已有成片请先取回；仍在处理或结果不明，请保留待审。只有确认没有可取回的结果，才可同意补做缺片。</p>
                    <label for="${safeId}-note">供应商核查依据</label>
                    <textarea id="${safeId}-note" rows="2" maxlength="1000" placeholder="填写查询时间、记录和实际结果" ${controls.bind({input: (_, field) => {
                        const card = field.closest('.chat-action-card');
                        card.querySelector('.video-gate-submit').disabled = !field.value.trim() || card.dataset.confirming === '1';
                    }})}></textarea>
                </div>` : ''}
                <div class="confirm-req-btns video-gate-actions">
                    ${action.can_finish_trial === true ? `<button class="btn btn-sm btn-primary" ${controls.click(() => decide('finish_trial'))}>验收试片并结束测试</button>` : ''}
                    <button class="btn btn-sm${action.can_finish_trial === true ? '' : ' btn-primary'}" ${controls.click(() => decide(jobs.length ? 'review' : 'confirm'))}>${action.previewOnly ? '读取当前确认卡' : jobs.length ? '核查旧任务（'+jobs.length+'）' : action.can_finish_trial === true ? '继续后续制作' : '✅ 确认，继续'}</button>
                    ${action.previewOnly ? '' : `<button class="btn btn-sm" ${controls.click(() => decide('reject'))}>✗ 打回修改</button>`}
                </div>
                ${jobs.length ? `<div class="confirm-req-btns video-gate-review-actions" hidden>
                    <button class="btn btn-sm btn-primary video-gate-submit" disabled ${controls.click(() => decide('confirm'))}>确认试片并同意补做缺片</button>
                    <button class="btn btn-sm" ${controls.click(() => showVideoGateReview(document.getElementById(safeId), false))}>返回试片，保留待审</button>
                </div>` : ''}`}
        </div>`;
}

/** 构建单张 confirm_requirement 卡片 HTML（供单张和批量场景复用） */
function _buildConfirmCardHtml(controls, action) {
    const priorityLabel = {'critical':'🔴 紧急','high':'🟠 高','medium':'🟡 中','low':'🟢 低'}[action.priority] || action.priority;
    const safeId = _nextCardId('req_confirm');
    const imagesJson = action.images && action.images.length ? escapeHtml(JSON.stringify(action.images)) : '';
    const imagesPreview = action.images && action.images.length
        ? `<div class="confirm-card-images">${action.images.map(u => `<img src="${escapeHtml(u)}" class="confirm-card-img" ${controls.click((event, node) => { event.stopPropagation(); window.open(node.src,'_blank'); })} title="点击查看大图">`).join('')}</div>`
        : '';
    return `
        <div class="chat-action-card chat-confirm-card" id="${safeId}"
             data-title="${escapeHtml(action.title)}"
             data-description="${escapeHtml(action.description || '')}"
             data-priority="${escapeHtml(action.priority || 'medium')}"
             data-images="${imagesJson}"
             data-message-id="${escapeHtml(action._message_id || '')}"
             style="border-left-color: var(--primary);">
            <div class="action-title">📋 识别到新需求，是否创建？</div>
            <div class="action-detail">
                <div class="confirm-req-title">${escapeHtml(action.title)}</div>
                <div class="confirm-req-desc">${escapeHtml(action.description || '')}</div>
                <div class="confirm-req-meta">优先级：${priorityLabel}</div>
                ${imagesPreview}
            </div>
            ${_sessionMaterialPickerHtml()}
            <div class="confirm-req-btns">
                <button class="btn btn-sm btn-primary" ${controls.click(() => doConfirmRequirement(safeId))}>✅ 确认创建</button>
                <button class="btn btn-sm" ${controls.click(() => doCancelRequirement(safeId))}>✗ 取消</button>
            </div>
        </div>`;
}

function appendChatBubble(role, content, timestamp = null, action = null, images = [], actions = [], thinking = [], _container = null, llmMeta = null) {
    const controls = createRenderActions();
    const container = _container || (chatState.chatMode === 'group'
        ? (document.getElementById('groupChatMessages') || document.getElementById('chatMessages'))
        : document.getElementById('chatMessages'));
    const msgEl = document.createElement('div');
    msgEl.className = `chat-msg ${role}`;
    // 会话溯源：给带 _message_id 的气泡打上 data-msg-id，供 locateSourceMessage 定位
    if (action?._message_id) msgEl.dataset.msgId = action._message_id;

    const timeStr = timestamp ? formatTime(timestamp) : formatTime(new Date().toISOString());

    let actionHtml = '';

    // 批量 confirm_requirement / confirm_bug 卡片（文档分析场景）
    if (actions && actions.length > 1) {
        actionHtml = actions.map(a => _buildConfirmCardHtml(controls, a)).join('');
    } else if (action && action.type === 'requirement_created') {
        actionHtml = `
            <div class="chat-action-card">
                <div class="action-title">✅ 需求已创建</div>
                <div class="action-detail">
                    <strong>${escapeHtml(action.title)}</strong><br>
                    优先级: ${action.priority || 'medium'}
                </div>
                ${createdRequirementLinks(controls,projectState.currentProjectId,action.requirement_id)}
            </div>
        `;
    } else if (action && action.type === 'open_project') {
        actionHtml = `
            <div class="chat-action-card" style="border-left-color: var(--accent);">
                <div class="action-title">📂 打开项目</div>
                <div class="action-detail"><strong>${escapeHtml(action.name || '')}</strong></div>
                ${action.project_id ? `<span class="action-link" ${controls.click(() => showProjectDetail(action.project_id))}>进入项目 →</span>` : ''}
            </div>
        `;
    } else if (action && action.type === 'project_created') {
        actionHtml = `
            <div class="chat-action-card" style="border-left-color: var(--success);">
                <div class="action-title">🎉 项目已创建</div>
                <div class="action-detail">
                    <strong>${escapeHtml(action.name || '')}</strong><br>
                    ${action.tech_stack ? '技术栈: ' + escapeHtml(action.tech_stack) + '<br>' : ''}
                    ${action.git_remote_url ? 'Git: ' + escapeHtml(action.git_remote_url) : ''}
                </div>
                ${action.project_id ? `<span class="action-link" ${controls.click(() => showProjectDetail(action.project_id))}>进入项目 →</span>` : ''}
            </div>
        `;
    } else if (action && action.type === 'requirement_paused') {
        actionHtml = `
            <div class="chat-action-card" style="border-left-color: var(--warning);">
                <div class="action-title">⏸️ 需求已暂停</div>
                <div class="action-detail">
                    <strong>${escapeHtml(action.title)}</strong><br>
                    ${action.reason ? '原因: ' + escapeHtml(action.reason) : ''}
                </div>
                <span class="action-link" ${controls.click(() => switchTab('requirements'))}>查看需求列表 →</span>
            </div>
        `;
    } else if (action && action.type === 'requirement_resumed') {
        actionHtml = `
            <div class="chat-action-card" style="border-left-color: var(--success);">
                <div class="action-title">▶️ 需求已恢复</div>
                <div class="action-detail">
                    <strong>${escapeHtml(action.title)}</strong><br>
                    需求已恢复执行
                </div>
                <span class="action-link" ${controls.click(() => switchTab('requirements'))}>查看需求列表 →</span>
            </div>
        `;
    } else if (action && action.type === 'confirm_close_requirement') {
        // 关闭需求确认卡片（v0.20：不再直接执行，先让用户确认）
        const safeId = _nextCardId('close_req');
        actionHtml = `
            <div class="chat-action-card chat-confirm-card" id="${safeId}"
                 data-req-id="${escapeHtml(action.requirement_id || '')}"
                 data-reason="${escapeHtml(action.reason || '')}"
                 data-message-id="${escapeHtml(action._message_id || '')}"
                 style="border-left-color: var(--danger, var(--ads-c-ea4a5a));">
                <div class="action-title">⚠️ 确认关闭需求？</div>
                <div class="action-detail">
                    <div class="confirm-req-title">${escapeHtml(action.title || '')}</div>
                    ${action.pending_tickets > 0
                        ? `<div class="confirm-req-meta" style="color:var(--warning);">将同时取消 <strong>${action.pending_tickets}</strong> 个未完成工单</div>`
                        : ''}
                    ${action.reason ? `<div class="confirm-req-meta">原因：${escapeHtml(action.reason)}</div>` : ''}
                </div>
                <div class="confirm-req-btns">
                    <button class="btn btn-sm btn-danger" ${controls.click(() => doConfirmCloseRequirement(safeId))}>🚫 确认关闭</button>
                    <button class="btn btn-sm" ${controls.click(() => doCancelCloseRequirement(safeId))}>✗ 取消</button>
                </div>
            </div>`;
    } else if (action && action.type === 'requirement_closed') {
        actionHtml = `
            <div class="chat-action-card" style="border-left-color: var(--danger, var(--ads-c-ea4a5a));">
                <div class="action-title">🚫 需求已关闭</div>
                <div class="action-detail">
                    <strong>${escapeHtml(action.title)}</strong><br>
                    ${action.reason ? '原因: ' + escapeHtml(action.reason) : ''}
                    ${action.cancelled_tickets > 0 ? '<br>同时取消了 ' + action.cancelled_tickets + ' 个关联工单' : ''}
                </div>
                <span class="action-link" ${controls.click(() => switchTab('requirements'))}>查看需求列表 →</span>
            </div>
        `;
    } else if (action && action.type === 'document_generated') {
        actionHtml = `
            <div class="chat-action-card" style="border-left-color: var(--info);">
                <div class="action-title">📄 文档已生成</div>
                <div class="action-detail">
                    <strong>${escapeHtml(action.title || action.path || '')}</strong><br>
                    路径: <code>${escapeHtml(action.path || '')}</code>
                    ${action.commit ? '<br>Commit: ' + escapeHtml(action.commit) : ''}
                </div>
                ${action.path ? `<span class="action-link" draggable="true" data-file-path="${escapeHtml(action.path)}" ${controls.click(() => openRepoFileFromChat(action.path))}>查看仓库文件 →</span>` : `<span class="action-link" ${controls.click(() => switchTab('repo'))}>查看仓库文件 →</span>`}
            </div>
        `;
    } else if (action && action.type === 'git_result') {
        const gitIcons = {switch_branch: '🌿', list_branches: '🌿', log: '📜', read_file: '📄', merge: '🔀'};
        // read_file 时尝试从 action.path 或 action.message 中提取路径
        const gitFilePath = action.path || (action.action === 'read_file' ? extractPathFromGitMsg(action.message || '') : '');
        const gitLinkHtml = action.action === 'switch_branch'
            ? `<span class="action-link" ${controls.click(() => { switchTab('repo'); loadRepoPage(true); })}>查看仓库文件 →</span>`
            : action.action === 'read_file' && gitFilePath
                ? `<span class="action-link" draggable="true" data-file-path="${escapeHtml(gitFilePath)}" ${controls.click(() => openRepoFileFromChat(gitFilePath))}>查看文件 →</span>`
                : '';
        actionHtml = `
            <div class="chat-action-card" style="border-left-color: var(--info);">
                <div class="action-title">${gitIcons[action.action] || '🔧'} Git: ${escapeHtml(action.action || '')}</div>
                <div class="action-detail">${formatChatContent(controls, action.message || '')}</div>
                ${gitLinkHtml}
            </div>
        `;
    } else if (action && action.type === '_save_to_docs') {
        const safeId = _nextCardId('save_doc');
        // 同名文件加序号避免覆盖：docs/foo.md → docs/foo_2.md
        const baseName = action.filename.replace(/\.md$/i, '');
        const ext = action.filename.match(/\.md$/i) ? '.md' : ('.' + action.filename.split('.').pop());
        const seq = chatState.cardSeq;   // 每个卡片序号唯一，用于区分同名文件
        const destPath = 'docs/' + baseName + (action._dupIdx > 1 ? `_${action._dupIdx}` : '') + ext;
        window._pendingDocSaves = window._pendingDocSaves || {};
        window._pendingDocSaves[safeId] = { filename: destPath, text: action.text };
        actionHtml = `
            <div class="chat-action-card chat-confirm-card" id="${safeId}"
                 style="border-left-color: var(--info);">
                <div class="action-title">📁 是否保存到项目文档？</div>
                <div class="action-detail">
                    <div class="confirm-req-title">${escapeHtml(action.filename)}</div>
                    <div class="confirm-req-meta">保存路径：<code>${escapeHtml(destPath)}</code></div>
                </div>
                <div class="confirm-req-btns">
                    <button class="btn btn-sm btn-primary" ${controls.click(() => doSaveDocToRepo(safeId))}>💾 保存到 docs/</button>
                    <button class="btn btn-sm" ${controls.click((_event, node) => node.closest('.chat-action-card').remove())}>✗ 不保存</button>
                </div>
            </div>`;
    } else if (action && action.type === 'error') {
        actionHtml = `
            <div class="chat-action-card" style="border-left-color: var(--danger, var(--ads-c-ea4a5a));">
                <div class="action-title">⚠️ 操作失败</div>
                <div class="action-detail">${escapeHtml(action.message || '未知错误')}</div>
            </div>
        `;
    } else if (action && action._state && action._state !== 'pending'
               && ['confirm_requirement', 'confirm_project', 'confirm_bug', 'confirm_direct_ticket'].includes(action.type)) {
        // v0.19.1：刷新回来的已执行 / 已取消卡片直接走摘要渲染，避免重复可点按钮
        actionHtml = renderActionStateSummary(controls, action);
    } else if (action && action.type === 'confirm_direct_ticket') {
        actionHtml = _buildConfirmDirectTicketCardHtml(controls, action);
    } else if (action && action.type === 'confirm_video_gate') {
        actionHtml = _buildConfirmVideoGateCardHtml(controls, action);
    } else if (action && action.type === 'confirm_requirement') {
        actionHtml = _buildConfirmCardHtml(controls, action);
    } else if (action && action.type === 'confirm_project') {
        // v0.20：历史对话里 action_state 可能未保存，但项目已存在
        // 如果当前正在项目内查看（从「项目创建对话」history 进来），视为已创建
        if (!action._state || action._state === 'pending') {
            const matchedPid = action._result?.project_id
                || (projectState.currentProjectId && action.git_remote_url ? projectState.currentProjectId : null);
            if (matchedPid) {
                // 伪造 executed 状态，渲染摘要卡
                action._state = 'executed';
                action._result = action._result || {
                    project_id: matchedPid,
                    name: action.name || '',
                };
            }
        }
        if (action._state && action._state !== 'pending') {
            actionHtml = renderActionStateSummary(controls, action);
        } else {
        const safeId = _nextCardId('proj_confirm');
        const traitsArr = Array.isArray(action.traits) ? action.traits : [];
        const traitsJsonAttr = escapeHtml(JSON.stringify(traitsArr));
        const traitChips = _buildConfirmProjectTraitsRowHtml(controls,
            safeId,
            traitsArr,
            action.detected_traits || action.scan_result?.detected_traits || []
        );
        const presetBadge = action.preset_id
            ? `<div class="confirm-req-meta" style="font-size:11px; color:var(--text-muted);">📦 Preset: ${escapeHtml(action.preset_id)}</div>`
            : '';
        actionHtml = `
            <div class="chat-action-card chat-confirm-card chat-confirm-project-card" id="${safeId}"
                 data-name="${escapeHtml(action.name || '')}"
                 data-description="${escapeHtml(action.description || '')}"
                 data-tech-stack="${escapeHtml(action.tech_stack || '')}"
                 data-git-remote-url="${escapeHtml(action.git_remote_url || '')}"
                 data-local-repo-path="${escapeHtml(action.local_repo_path || '')}"
                 data-traits="${traitsJsonAttr}"
                 data-preset-id="${escapeHtml(action.preset_id || '')}"
                 data-message-id="${escapeHtml(action._message_id || '')}"
                 style="border-left-color: var(--accent);">
                <div class="action-title">📦 识别到新建项目意图，是否创建？</div>
                <div class="action-detail">
                    <div class="confirm-proj-name-row">
                        <label class="confirm-proj-name-label">项目名称</label>
                        <input type="text" class="confirm-proj-name-input" id="projName_${safeId}"
                               value="${escapeHtml(action.name || '')}"
                               placeholder="输入项目名称"
                               ${controls.bind({input: () => updateProjRepoName(safeId)})}>
                    </div>
                    ${action.local_repo_path ? `<div class="confirm-req-meta">本地路径：<code>${escapeHtml(action.local_repo_path)}</code></div>` : `<div class="confirm-req-meta" style="color:var(--text-muted);font-size:11px;" id="confirmProjDefaultPath_${safeId}">本地路径：自动生成（加载中…）</div>`}
                </div>
                <!-- 折叠详情：默认收起，点「查看详情」展开 -->
                <div class="action-detail" id="projDetail_${safeId}" style="display:none;">
                    <div class="confirm-proj-repo-hint" id="projRepoHint_${safeId}"></div>
                    ${action.description ? `<div class="confirm-req-desc">${escapeHtml(action.description)}</div>` : ''}
                    <div class="confirm-req-meta">
                        Git 仓库：<code>${escapeHtml(action.git_remote_url || '')}</code>
                    </div>
                    ${action.tech_stack ? `<div class="confirm-req-meta">技术栈：${escapeHtml(action.tech_stack)}</div>` : ''}
                    ${traitChips}
                    ${presetBadge}
                    <div id="preview_${safeId}" style="margin-top:10px; padding:10px; background:var(--bg); border-radius:6px; font-size:12px;">
                        <div style="color:var(--text-muted);">🔄 预计组装...</div>
                    </div>
                </div>
                <div class="confirm-req-btns">
                    <button class="btn btn-sm btn-primary" ${controls.click(() => doConfirmProject(safeId))}>✅ 确认创建</button>
                    <button class="btn btn-sm" ${controls.click(() => doCancelProject(safeId))}>✗ 取消</button>
                    <button class="btn btn-sm" id="projDetailBtn_${safeId}" ${controls.click(() => _toggleProjectCardDetail(safeId))}>🔎 查看详情</button>
                </div>
            </div>
        `;
        // 卡片插入 DOM 后：默认路径 + repo 名预览（预计组装预览延迟到首次展开详情）
        setTimeout(() => updateProjRepoName(safeId), 80);
        if (!action.local_repo_path) {
            setTimeout(async () => {
                const el = document.getElementById(`confirmProjDefaultPath_${safeId}`);
                if (!el) return;
                try {
                    const d = await api('/system/settings/projects_default_dir');
                    const dir = d.value || 'backend/projects/';
                    const safeName = (action.name || '').replace(/[<>:"/\\|?*]/g, '-');
                    el.innerHTML = `本地路径：<code>${escapeHtml(dir + '\\' + safeName)}</code>`;
                } catch (_) {
                    el.textContent = '本地路径：自动生成到 backend/projects/';
                }
            }, 100);
        }
        } // end else (!_state || pending)
    } else if (action && action.type === 'propose_icebreak') {
        actionHtml = renderIcebreakCard(controls, action);
    } else if (action && action.type === 'propose_ue_framework') {
        actionHtml = renderUEFrameworkCard(controls, action);
    } else if (action && action.type === 'ue_screenshot_result') {
        // 截图结果卡：显示效果图
        const shots = action.screenshots || [];
        const imgsHtml = shots.map(url =>
            `<div style="margin:6px 0;">
               <img src="${escapeHtml(url)}" style="max-width:100%;border-radius:6px;cursor:pointer;"
                    ${controls.click((_event, node) => window.open(node.src,'_blank'))} title="点击查看原图"
                    alt="图片加载失败">
             </div>`
        ).join('');
        actionHtml = `
        <div class="chat-action-card" style="border-left-color:var(--success);">
            <div class="action-title">📸 Editor 截图</div>
            <div class="action-detail">
                ${imgsHtml || '<span style="color:var(--text-muted);font-size:11px;">无截图</span>'}
            </div>
        </div>`;
    } else if (action && action.type === 'confirm_requirements_batch') {
        const safeId = _nextCardId('req_batch');
        const reqs = Array.isArray(action.requirements) ? action.requirements : [];
        const priorityLabel = {'critical':'🔴 紧急','high':'🟠 高','medium':'🟡 中','low':'🟢 低'};
        const rowsHtml = reqs.map((r, i) => `
            <label class="req-batch-row" style="display:flex;align-items:flex-start;gap:8px;padding:6px 4px;border-bottom:1px solid var(--border);cursor:pointer;">
                <input type="checkbox" checked data-idx="${i}"
                       style="margin-top:3px;flex-shrink:0;accent-color:var(--primary);">
                <div style="flex:1;min-width:0;">
                    <div style="font-weight:600;font-size:12px;color:var(--text);">${escapeHtml(r.title)}</div>
                    ${r.description ? `<div style="font-size:11px;color:var(--text-muted);margin-top:2px;white-space:pre-wrap;">${escapeHtml(r.description.slice(0, 120))}${r.description.length > 120 ? '…' : ''}</div>` : ''}
                </div>
                <span style="flex-shrink:0;font-size:11px;">${priorityLabel[r.priority] || r.priority || '🟡 中'}</span>
            </label>`).join('');
        const reqsJson = escapeHtml(JSON.stringify(reqs));
        actionHtml = `
            <div class="chat-action-card chat-confirm-card" id="${safeId}"
                 data-requirements="${reqsJson}"
                 style="border-left-color:var(--primary);">
                <div class="action-title">📋 识别到 ${reqs.length} 条需求，勾选后批量创建${action.summary ? `：${escapeHtml(action.summary)}` : ''}</div>
                <div class="action-detail" style="margin:8px 0;max-height:320px;overflow-y:auto;">
                    ${rowsHtml}
                </div>
                <div style="font-size:11px;color:var(--text-muted);margin-bottom:6px;">已勾选 <span id="${safeId}_count">${reqs.length}</span> / ${reqs.length} 条</div>
                <div class="confirm-req-btns">
                    <button class="btn btn-sm btn-primary" ${controls.click(() => doConfirmRequirementsBatch(safeId))}>⏸ 创建为暂停状态（手动开始）</button>
                    <button class="btn btn-sm" ${controls.click(() => doCancelRequirement(safeId))}>✗ 取消</button>
                </div>
            </div>
        `;
        // 更新勾选计数
        setTimeout(() => {
            const card = document.getElementById(safeId);
            if (!card) return;
            card.querySelectorAll('input[type=checkbox]').forEach(cb => {
                cb.addEventListener('change', () => {
                    const checked = card.querySelectorAll('input[type=checkbox]:checked').length;
                    const countEl = document.getElementById(`${safeId}_count`);
                    if (countEl) countEl.textContent = checked;
                });
            });
        }, 50);
    } else if (action && action.type === 'ci_build_diagnosis') {
        actionHtml = renderCIBuildDiagnosisCard(controls, action);
    } else if (action && action.type === 'confirm_save_doc') {
        const safeId = _nextCardId('save_doc');
        const preview = (action.content || '').slice(0, 200).replace(/\n/g, ' ');
        actionHtml = `
            <div class="chat-action-card chat-confirm-card" id="${safeId}"
                 data-project-id="${escapeHtml(action.project_id || '')}"
                 data-filename="${escapeHtml(action.filename || '')}"
                 data-content="${escapeHtml(action.content || '')}"
                 style="border-left-color: var(--success);">
                <div class="action-title">💾 保存为项目文档</div>
                <div class="action-detail">
                    <div class="confirm-req-title">${escapeHtml(action.title || action.filename || '')}</div>
                    <div class="confirm-req-meta">
                        项目：<strong>${escapeHtml(action.project_name || action.project_id || '')}</strong>
                        &nbsp;·&nbsp; 路径：<code>docs/${escapeHtml(action.filename || '')}</code>
                    </div>
                    <div class="confirm-req-desc" style="margin-top:6px; font-family:monospace; white-space:pre-wrap;">${escapeHtml(preview)}${(action.content || '').length > 200 ? '…' : ''}</div>
                </div>
                <div class="confirm-req-btns">
                    <button class="btn btn-sm btn-primary" ${controls.click(() => doConfirmSaveDoc(safeId))}>💾 确认保存</button>
                    <button class="btn btn-sm" ${controls.click((_event, node) => node.closest('.chat-action-card').remove())}>✗ 取消</button>
                </div>
            </div>
        `;
    } else if (action && action.type === 'confirm_bug') {
        const priorityLabel = {'critical':'🔴 紧急','high':'🟠 高','medium':'🟡 中','low':'🟢 低'}[action.priority] || action.priority;
        const safeId = _nextCardId('bug_confirm');
        const imagesJson = action.images && action.images.length ? escapeHtml(JSON.stringify(action.images)) : '';
        const imagesPreview = action.images && action.images.length
            ? `<div class="confirm-card-images">${action.images.map(u => `<img src="${escapeHtml(u)}" class="confirm-card-img" ${controls.click((event, node) => { event.stopPropagation(); window.open(node.src,'_blank'); })} title="点击查看大图">`).join('')}</div>`
            : '';
        actionHtml = `
            <div class="chat-action-card chat-confirm-card chat-confirm-bug-card" id="${safeId}"
                 data-title="${escapeHtml(action.title)}"
                 data-description="${escapeHtml(action.description)}"
                 data-priority="${escapeHtml(action.priority)}"
                 data-requirement-id="${escapeHtml(action.requirement_id || '')}"
                 data-images="${imagesJson}"
                 data-message-id="${escapeHtml(action._message_id || '')}"
                 style="border-left-color: var(--danger, var(--ads-c-ea4a5a));">
                <div class="action-title">🐛 识别到 BUG，是否上报？</div>
                <div class="action-detail">
                    <div class="confirm-req-title">${escapeHtml(action.title)}</div>
                    <div class="confirm-req-desc">${escapeHtml(action.description)}</div>
                    <div class="confirm-req-meta">优先级：${priorityLabel}</div>
                    ${imagesPreview}
                </div>
                <div class="confirm-req-btns">
                    <button class="btn btn-sm btn-danger" ${controls.click(() => doConfirmBug(safeId))}>🐛 确认上报</button>
                    <button class="btn btn-sm" ${controls.click(() => doCancelRequirement(safeId))}>✗ 取消</button>
                </div>
            </div>
        `;
    } else if (action && action._state && action._state !== 'pending'
               && action.type === 'generate_image') {
        actionHtml = renderActionStateSummary(controls, action);
    } else if (action && action.type === 'generate_image') {
        actionHtml = renderGenerateImageCard(controls, action);
    } else if (action && action.type === 'generate_video') {
        // 待确认 → 参数卡；已执行 → 生成中占位（函数内部按 _state 分流）
        actionHtml = renderGenerateVideoCard(controls, action);
    } else if (action && action.type) {
        // 未在此处显式处理的 action type（如 error_alert、group_agent_reply 等）
        // 走通用路由器，避免丢失内容
        const _fallbackHtml = _buildAnyActionCardHtml(controls, action);
        if (_fallbackHtml && _fallbackHtml !== '__rendered__') actionHtml = _fallbackHtml;
    }

    // 图片展示（用户发送的图片）
    const imagesHtml = (images && images.length > 0)
        ? `<div class="chat-bubble-images">${images.map(src =>
            `<span class="chat-bubble-img-wrap">
                <img class="chat-bubble-img" src="${escapeHtml(src)}" alt="图片" ${controls.click((_event, node) => openChatImageViewer(node.src))}>
                <button class="sm-img-collect" type="button" title="收进素材箱"
                    ${controls.click(event => { event.stopPropagation(); collectBubbleImage(src); })}>📎</button>
             </span>`
          ).join('')}</div>`
        : '';

    // assistant 消息底部工具栏（复制 + 保存为文件 + 保存到仓库）；用户气泡不显示工具栏，直接拖选复制
    const toolbarHtml = (role === 'assistant' && content && content.trim())
        ? _buildChatBubbleToolbarHtml(controls, projectState.currentProjectId)
        : '';

    // 思考面板（assistant 且有历史思考步骤时，在气泡前插入）
    let thinkingHtml = '';
    if (role === 'assistant' && thinking && thinking.length > 0) {
        // J-3b: 兼容两种格式
        // 旧格式（平铺）: [{tool, summary, duration_ms, args_hint}, ...]
        // 新格式（分组）: [{round, reasoning, steps:[...]}, ...]
        const isGrouped = thinking[0]?.round !== undefined;

        if (isGrouped) {
            // 新格式：按轮次渲染
            // 過濾空輪次（無推理+無工具）
            const visibleRounds = thinking.filter(r =>
                (r.reasoning || '').trim() ||
                (r.steps?.length || 0) > 0 ||
                (r.events?.length || 0) > 0 ||
                (r.tool_count || 0) > 0
            );
            const displayRounds = visibleRounds.length > 0 ? visibleRounds : thinking.slice(0, 1);
            const totalSteps = displayRounds.reduce((n, r) => n + (r.events?.length
                ? r.events.filter(e => e.type === 'tool').length
                : (r.steps?.length || 0)), 0);
            const roundsHtml = displayRounds.map((r, index) => {
                const reasoning = r.reasoning || '';
                const snippet = reasoning.replace(/\n+/g, ' ').slice(0, 120);
                const preview = reasoning.length > 120 ? snippet + '…' : snippet;

                let bodyHtml = '';
                if (r.events && r.events.length > 0) {
                    // 新格式：按 events 穿插顺序渲染
                    let toolCounter = 0;
                    bodyHtml = r.events.map(ev => {
                        if (ev.type === 'thinking') {
                            const html = window.marked
                                ? (() => { try { return marked.parse(ev.text); } catch(e) { return escapeHtml(ev.text); } })()
                                : escapeHtml(ev.text);
                            return `<div class="crp-round-thinking">${html}</div>`;
                        } else if (ev.type === 'tool') {
                            toolCounter++;
                            const label = _TOOL_LABELS[ev.tool] || `🔧 ${ev.tool}`;
                            const dur = ev.duration_ms > 0 ? ` (${ev.duration_ms}ms)` : '';
                            const failed = toolFailed(ev);
                            const summary = `${failed ? '✗' : '✓'} ${(ev.summary || ev.error || '').slice(0, 80)}${dur}`;
                            const resultHtml = ev.result ? _formatToolResult(controls, ev.tool, ev.result) : '';
                            const hasResult = !!resultHtml;
                            const taskId = ev.task_id || '';
                            const jumpBtn = taskId ? `<span class="ctp-step-jump" title="跳转到后台任务" ${controls.click(event => { event.stopPropagation(); _jumpToCliTask(taskId); })}>↗</span>` : '';
                            return `<div class="ctp-step ${failed ? 'ctp-step-error' : 'ctp-step-done'}" data-tool="${escapeHtml(ev.tool)}">
                                <div class="ctp-step-row1">
                                    <span class="ctp-step-seq">${toolCounter}</span>
                                    <span class="ctp-step-dot"></span>
                                    <span class="ctp-step-label">${escapeHtml(label)}</span>
                                    <span class="ctp-step-status">${escapeHtml(summary)}</span>
                                    ${hasResult ? toolResultToggle(controls) : ''}
                                    ${jumpBtn}
                                </div>
                                ${ev.args_hint ? `<div class="ctp-step-row2">${escapeHtml(ev.args_hint)}</div>` : ''}
                                ${hasResult ? `<div class="ctp-step-result">${resultHtml}</div>` : ''}
                            </div>`;
                        }
                        return '';
                    }).join('');
                } else {
                    // 旧格式兼容：先思考块，后工具列表
                    const thinkingHtmlInner = reasoning
                        ? (window.marked ? (() => { try { return marked.parse(reasoning); } catch(e) { return escapeHtml(reasoning); } })() : escapeHtml(reasoning))
                        : '';
                    const stepsHtml = (r.steps || []).map((s, idx) => {
                        const label = _TOOL_LABELS[s.tool] || `🔧 ${s.tool}`;
                        const dur = s.duration_ms > 0 ? ` (${s.duration_ms}ms)` : '';
                        const failed = toolFailed(s);
                        const summary = `${failed ? '✗' : '✓'} ${(s.summary || s.error || '').slice(0, 80)}${dur}`;
                        const resultHtml = s.result ? _formatToolResult(controls, s.tool, s.result) : '';
                        const hasResult = !!resultHtml;
                        const taskId = s.task_id || '';
                        const jumpBtn = taskId ? `<span class="ctp-step-jump" title="跳转到后台任务" ${controls.click(event => { event.stopPropagation(); _jumpToCliTask(taskId); })}>↗</span>` : '';
                        return `<div class="ctp-step ${failed ? 'ctp-step-error' : 'ctp-step-done'}" data-tool="${escapeHtml(s.tool)}">
                            <div class="ctp-step-row1">
                                <span class="ctp-step-seq">${idx + 1}</span>
                                <span class="ctp-step-dot"></span>
                                <span class="ctp-step-label">${escapeHtml(label)}</span>
                                <span class="ctp-step-status">${escapeHtml(summary)}</span>
                                ${hasResult ? toolResultToggle(controls) : ''}
                                ${jumpBtn}
                            </div>
                            ${s.args_hint ? `<div class="ctp-step-row2">${escapeHtml(s.args_hint)}</div>` : ''}
                            ${hasResult ? `<div class="ctp-step-result">${resultHtml}</div>` : ''}
                        </div>`;
                    }).join('');
                    bodyHtml = (thinkingHtmlInner ? `<div class="crp-round-thinking">${thinkingHtmlInner}</div>` : '') + stepsHtml;
                }

                const open = !!bodyHtml;
                const firstTool = r.steps?.[0]?.tool || r.events?.find(e => e.type === 'tool')?.tool;
                const roundNumber = Number(r.round);
                return `<div class="crp-round-group crp-round-done${open ? ' crp-round-expanded' : ''}">
                    ${traceRoundHeader(controls, Number.isInteger(roundNumber) && roundNumber > 0 ? roundNumber : index + 1, {
                        previewHtml: escapeHtml(preview || (firstTool ? (_TOOL_LABELS[firstTool] || firstTool) : '无详细记录')),
                        placeholder: !preview, open, empty: !open,
                    })}
                    <div class="crp-round-body">${bodyHtml}</div>
                </div>`;
            }).join('');
            thinkingHtml = `
            <div class="crp-rounds-panel crp-collapsed">
                ${tracePanelHeader(controls, `${displayRounds.length} 轮 · ${totalSteps} 步`)}
                <div class="crp-rounds-body">${roundsHtml}</div>
            </div>`;
        } else {
            // 旧格式（平铺）：转换成新格式的 crp-rounds-panel 渲染
            const steps = thinking.map((s, index) => {
                const label = _TOOL_LABELS[s.tool] || `🔧 ${s.tool}`;
                const dur = (s.duration_ms > 0) ? ` (${s.duration_ms}ms)` : '';
                const failed = toolFailed(s);
                const summaryText = `${failed ? '✗' : '✓'} ${(s.summary || s.error || '').slice(0, 80)}${dur}`;
                const resultHtml = s.result ? _formatToolResult(controls, s.tool, s.result) : '';
                return `<div class="ctp-step ${failed ? 'ctp-step-error' : 'ctp-step-done'}" data-tool="${escapeHtml(s.tool)}">
                    <div class="ctp-step-row1">
                        <span class="ctp-step-seq">${index + 1}</span><span class="ctp-step-dot"></span>
                        <span class="ctp-step-label">${escapeHtml(label)}</span><span class="ctp-step-status">${escapeHtml(summaryText)}</span>
                        ${resultHtml ? toolResultToggle(controls) : ''}
                    </div>
                    ${s.args_hint ? `<div class="ctp-step-row2">${escapeHtml(s.args_hint)}</div>` : ''}
                    ${resultHtml ? `<div class="ctp-step-result">${resultHtml}</div>` : ''}
                </div>`;
            }).join('');
            thinkingHtml = `
            <div class="crp-rounds-panel crp-collapsed">
                ${tracePanelHeader(controls, `${thinking.length} 步`)}
                <div class="crp-rounds-body">
                    <div class="crp-round-group crp-round-done crp-round-expanded">
                        ${traceRoundHeader(controls, null, { open: true })}
                        <div class="crp-round-body">${steps}</div>
                    </div>
                </div>
            </div>`;
        }
    }

    const bubbleHtml = role === 'assistant'
        ? formatAssistantChatContent(controls, content,
            (thinking || []).flatMap(round => (round.steps || []).concat(round.events || [], round).flatMap(generatedToolImages)))
        : formatChatContent(controls, content);
    controls.mount(msgEl, `
        ${role === 'user'
            ? '<div class="chat-msg-avatar">👤</div>'
            : _buildAssistantAvatar(controls, llmMeta)}
        <div class="chat-msg-content">
            ${imagesHtml}
            ${(bubbleHtml || actionHtml) ? `<div class="chat-msg-bubble">${bubbleHtml}${actionHtml}</div>` : ''}
            ${toolbarHtml}
            <div class="chat-msg-time">${timeStr}</div>
        </div>
    `);
    // 思考面板插入到消息气泡前面（作为兄弟节点），与实时流式路径保持一致
    if (thinkingHtml) {
        groupSavedToolSteps(controls.append(container, thinkingHtml));
    }
    container.appendChild(msgEl);
}

/**
 * 追加群聊 Agent 专属气泡
 */
function appendGroupAgentBubble(agentName, emoji, color, content, timestamp = null) {
    const controls = createRenderActions();
    const groupContainer = document.getElementById('groupChatMessages');
    const container = (chatState.chatMode === 'group' && groupContainer) ? groupContainer : document.getElementById('chatMessages');
    const msgEl = document.createElement('div');
    msgEl.className = 'chat-msg assistant group-agent-msg';
    const timeStr = formatTime(timestamp || new Date().toISOString());
    controls.mount(msgEl, `
        <div class="chat-msg-avatar group-agent-avatar" title="${escapeHtml(agentName)} · 点击配置模型"
             ${controls.click(event => { event.stopPropagation(); showAgentLlmConfigModal(agentName); })}
             style="background:${escapeHtml(color)}20;border:1.5px solid ${escapeHtml(color)}40;color:${escapeHtml(color)};font-size:16px;cursor:pointer;">${escapeHtml(emoji)}</div>
        <div class="chat-msg-content">
            <div class="group-agent-name" style="color:${escapeHtml(color)};font-size:11px;font-weight:600;margin-bottom:3px;margin-left:2px;">${escapeHtml(agentName)}</div>
            <div class="chat-msg-bubble" style="border-left:3px solid ${escapeHtml(color)}40;">${formatChatContent(controls, content)}</div>
            ${_buildChatBubbleToolbarHtml(controls, projectState.currentProjectId)}
            <div class="chat-msg-time">${timeStr}</div>
        </div>
    `);
    container.appendChild(msgEl);
}

/** 用户确认将上传的文档保存到项目 docs/ */
async function doSaveDocToRepo(cardId) {
    const controls = createRenderActions();
    const pending = (window._pendingDocSaves || {})[cardId];
    const card = document.getElementById(cardId);
    if (!pending || !projectState.currentProjectId) return;

    const btn = card ? card.querySelector('.btn-primary') : null;
    if (btn) { btn.disabled = true; btn.textContent = '保存中…'; }

    try {
        const resp = await api(`/projects/${projectState.currentProjectId}/chat/save-to-repo`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ filename: pending.filename, content: pending.text, session_id: projectState.currentChatSessionId || null }),
        });
        if (card) {
            controls.mount(card, `
                <div class="action-title">✅ 已保存</div>
                <div class="action-detail">
                    <code>${escapeHtml(resp.path || pending.filename)}</code>
                    ${resp.commit ? ` · commit <code>${escapeHtml(resp.commit.slice(0, 7))}</code>` : ''}
                </div>
                <span class="action-link" ${controls.click(() => switchTab('repo'))}>查看仓库文件 →</span>`);
            card.style.borderLeftColor = 'var(--success)';
        }
        delete window._pendingDocSaves[cardId];
        refreshSessionMaterials();
        showToast(`文档已保存到 ${resp.path || pending.filename}`, 'success');
    } catch (e) {
        if (btn) { btn.disabled = false; btn.textContent = '💾 保存到 docs/'; }
        showToast(`保存失败: ${e.message || e}`, 'error');
    }
}

/** 用户确认创建需求 */
/** v0.20 关闭需求确认 */
async function doConfirmCloseRequirement(cardId) {
    const controls = createRenderActions();
    const card = document.getElementById(cardId);
    if (!card || card.dataset.confirming === '1') return;
    card.dataset.confirming = '1';
    const reqId = card.dataset.reqId;
    const reason = card.dataset.reason || '用户通过聊天助手关闭';
    card.querySelectorAll('button').forEach(b => b.disabled = true);
    try {
        const r = await api(`/projects/${projectState.currentProjectId}/chat/confirm-close-requirement`, {
            method: 'POST',
            body: { requirement_id: reqId, reason },
        });
        controls.replace(card, `<div class="chat-action-card" style="border-left-color:var(--danger);">
            <div class="action-title">🚫 需求已关闭</div>
            <div class="action-detail">${escHtml(r.message || '操作完成')}</div>
            <span class="action-link" ${controls.click(() => switchTab('requirements'))}>查看需求列表 →</span>
        </div>`);
        showToast('需求已关闭', 'warning');
        setTimeout(() => { if (typeof loadRequirements === 'function') loadRequirements(); }, 500);
    } catch (e) {
        card.dataset.confirming = '0';
        card.querySelectorAll('button').forEach(b => b.disabled = false);
        showToast(`关闭失败: ${e.message}`, 'error');
    }
}

function doCancelCloseRequirement(cardId) {
    const card = document.getElementById(cardId);
    if (card) card.outerHTML = `<div class="chat-action-card" style="border-left-color:var(--text-muted);opacity:0.6;">
        <div class="action-title">✗ 已取消关闭操作</div>
    </div>`;
}

function showVideoGateReview(card, open) {
    const review = card.querySelector('.video-gate-review');
    if (!review) return;
    card.querySelector('.action-detail').hidden = open;
    card.querySelector('.video-gate-actions').hidden = open;
    review.hidden = !open;
    card.querySelector('.video-gate-review-actions').hidden = !open;
    if (open) {
        card.querySelector('video')?.pause();
        review.querySelector('textarea').focus();
    } else {
        card.querySelector('.video-gate-actions button').focus();
    }
}

async function doConfirmVideoGate(cardId, shownGate, action) {
    const card = document.getElementById(cardId);
    if (!card || card.dataset.confirming === '1') return;
    const ticketId = shownGate.ticket_id;
    const contextPid = projectState.currentProjectId;
    const pid = shownGate.project_id || contextPid;
    if (!ticketId || !pid || (contextPid && contextPid !== pid)) {
        showToast('请从所属项目的工单打开当前确认卡', 'error');
        return;
    }
    card.dataset.confirming = '1';
    const buttons = card.querySelectorAll('.confirm-req-btns button');
    buttons.forEach(b => b.disabled = true);
    try {
        const ticket = await api(`/projects/${encodeURIComponent(pid)}/tickets/${encodeURIComponent(ticketId)}?readonly=true`, {cache: 'no-store'});
        if (!card.isConnected || projectState.currentProjectId !== contextPid) return;
        const gate = ticket.pending_gate;
        if (ticket.id !== ticketId || ticket.project_id !== pid || !ticket.status?.endsWith('_ready') ||
            !gate || (gate._state && gate._state !== 'pending') || (gate.ticket_id && gate.ticket_id !== ticketId) ||
            (gate.project_id && gate.project_id !== pid)) {
            throw new Error('这张卡已不是当前待审节点。请重新打开工单查看最新状态。');
        }
        if (shownGate.previewOnly || videoGateSnapshot(gate) !== videoGateSnapshot(shownGate)) {
            const controls = createRenderActions();
            controls.replace(card, _buildConfirmVideoGateCardHtml(controls, {...gate, ticket_id: ticketId, project_id: pid}));
            showToast('已载入当前确认卡，请查看后再操作。', 'info');
            return;
        }
        if (action === 'review') {
            showVideoGateReview(card, true);
            return;
        }
        const recoveryNote = action === 'confirm' ? card.querySelector('.video-gate-review textarea')?.value.trim() || '' : '';
        if (action === 'confirm' && gate.reconcile_jobs?.length && !recoveryNote) {
            showVideoGateReview(card, true);
            return;
        }
        const reason = action === 'reject' ? window.prompt('请填写打回原因')?.trim() || '' : '';
        if (action === 'reject' && !reason) return;
        const resp = await requestRaw(`/api/tickets/${encodeURIComponent(ticketId)}/video-gate`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                action,
                reason,
                recovery_note: recoveryNote,
                message_id: gate._message_id || '',
                work_slug: gate.work_slug || '',
                preview_paths: gate.preview_paths || [],
            }),
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || data.message || resp.statusText);
        if (!card.isConnected || projectState.currentProjectId !== contextPid) return;
        card.querySelectorAll('.confirm-req-btns, .video-gate-review').forEach(el => el.remove());
        card.querySelector('.action-detail').hidden = false;
        const done = document.createElement('div');
        done.className = 'confirm-req-meta';
        done.textContent = action === 'finish_trial' ? '试片已验收，测试已结束'
            : action === 'confirm' ? '已确认，流水线继续' : '已打回';
        card.appendChild(done);
        showToast(done.textContent, 'success');
        if (card.closest('#drawerBody')) {
            setTimeout(() => { if (card.isConnected && projectState.currentProjectId === pid) openTicketDrawer(ticketId); }, 400);
        }
    } catch (e) {
        showToast(String(e.message || e), 'error');
    } finally {
        card.dataset.confirming = '0';
        buttons.forEach(b => b.disabled = false);
        const submit = card.querySelector('.video-gate-submit');
        if (submit) submit.disabled = !card.querySelector('.video-gate-review textarea').value.trim();
    }
}

function createdRequirementLinks(controls,pid,rid) {
    const locate = pid && rid ? `<button type="button" class="btn btn-sm" ${controls.click(() => {
        if(projectState.currentProjectId===pid)switchTab('canvas',{pid,req:rid});
    })}>在画布定位</button> ` : '';
    return locate + `<span class="action-link" ${controls.click(() => switchTab('requirements'))}>查看需求列表 →</span>`;
}
async function doConfirmRequirement(cardId) {
    const controls = createRenderActions();
    const card = document.getElementById(cardId);
    if (!card || !projectState.currentProjectId) return;
    if (card.dataset.confirming === '1') return;
    card.dataset.confirming = '1';
    const title = card.dataset.title || '';
    const description = card.dataset.description || '';
    const priority = card.dataset.priority || 'medium';
    const images = card.dataset.images ? JSON.parse(card.dataset.images) : [];
    const msgId = card.dataset.messageId || '';
    const btns = card.querySelector('.confirm-req-btns');
    if (btns) btns.innerHTML = '<span style="color:var(--text-muted);font-size:12px">⏳ 创建中...</span>';
    try {
        const pid=projectState.currentProjectId;
        const result = await api(`/projects/${pid}/chat/confirm-create-requirement`, {
            method: 'POST',
            body: { title, description, priority, images,
                    material_ids: _selectedMaterialIds(card),
                    source_message_id: msgId || null,
                    source_session_id: projectState.currentChatSessionId || null },
        });
        if(projectState.currentProjectId!==pid)return;
        invalidateCanvasOverview(pid,result.requirement_id);
        card.style.borderLeftColor = 'var(--success)';
        card.querySelector('.action-title').textContent = '✅ 需求已创建';
        if (btns) controls.mount(btns, createdRequirementLinks(controls,pid,result.requirement_id));
        showToast(`需求「${title}」已创建`, 'success');
        if (msgId) patchActionState(msgId, 'executed', { title, requirement_id:result.requirement_id, at: new Date().toISOString() });
        setTimeout(() => {
            if (typeof loadRequirements === 'function') loadRequirements();
            if (typeof refreshBoard === 'function') refreshBoard();
        }, 500);
    } catch (e) {
        card.dataset.confirming = '0';
        card.style.borderLeftColor = 'var(--danger, var(--ads-c-ea4a5a))';
        card.querySelector('.action-title').textContent = '⚠️ 创建失败';
        if (btns) controls.mount(btns, `<span style="color:var(--danger);font-size:12px">${escapeHtml(e.message)}</span>
            <button class="btn btn-sm btn-primary" ${controls.click(() => doConfirmRequirement(cardId))}>重试</button>`);
    }
}

/** 直接工单卡片：确认创建 */
async function doConfirmDirectTicket(cardId) {
    const controls = createRenderActions();
    const card = document.getElementById(cardId);
    if (!card || !projectState.currentProjectId) return;
    if (card.dataset.confirming === '1') return;
    card.dataset.confirming = '1';
    const title       = card.dataset.title || '';
    const description = card.dataset.description || '';
    const ticketType  = card.dataset.ticketType || 'feature';
    const startFrom   = card.dataset.startFrom || 'pending';
    const btns = card.querySelector('.confirm-req-btns');
    if (btns) btns.innerHTML = '<span style="color:var(--text-muted);font-size:12px">⏳ 创建中...</span>';
    try {
        const result = await api(`/projects/${projectState.currentProjectId}/tickets/create-direct`, {
            method: 'POST',
            body: { title, description, type: ticketType, start_from: startFrom, auto_start: true,
                    material_ids: _selectedMaterialIds(card),
                    source_message_id: card.dataset.messageId || null,
                    source_session_id: projectState.currentChatSessionId || null },
        });
        card.style.borderLeftColor = 'var(--success)';
        card.querySelector('.action-title').textContent = '✅ 工单已创建';
        const tid = result.ticket_id || '';
        if (btns) controls.mount(btns, tid
            ? `<button class="btn btn-sm btn-primary" ${controls.click(() => openTicketInChat(tid))}>👁 查看工单</button>`
            : `<span class="action-link" ${controls.click(() => switchTab('board'))}>查看看板 →</span>`);
        showToast(`工单「${title}」已创建`, 'success');
        const msgId = card.dataset.messageId || '';
        // 后端 create-direct 已按 source_message_id / 标题回填；前端再 patch 一次双保险
        if (msgId) patchActionState(msgId, 'executed', { title, ticket_id: tid, at: new Date().toISOString() });
        setTimeout(() => { if (typeof refreshBoard === 'function') refreshBoard(); }, 500);
    } catch (e) {
        card.dataset.confirming = '0';
        card.style.borderLeftColor = 'var(--danger, var(--ads-c-ea4a5a))';
        card.querySelector('.action-title').textContent = '⚠️ 创建失败';
        if (btns) btns.innerHTML = `<span style="color:var(--danger);font-size:12px">${escapeHtml(e.message)}</span>`;
    }
}

function doCancelDirectTicket(cardId) {
    const card = document.getElementById(cardId);
    if (!card) return;
    const msgId = card.dataset.messageId || '';
    if (msgId) patchActionState(msgId, 'cancelled', { at: new Date().toISOString() });
    card.outerHTML = `<div class="chat-action-card" style="border-left-color:var(--text-muted);opacity:0.6;"><div class="action-title">✗ 已取消</div></div>`;
}

/** 批量需求卡片：确认创建勾选项 */
async function doConfirmRequirementsBatch(cardId) {
    const controls = createRenderActions();
    const card = document.getElementById(cardId);
    if (!card || !projectState.currentProjectId) return;
    const reqs = JSON.parse(card.dataset.requirements || '[]');
    const checked = [...card.querySelectorAll('input[type=checkbox]:checked')].map(cb => parseInt(cb.dataset.idx));
    const toCreate = checked.map(i => reqs[i]).filter(Boolean);

    if (toCreate.length === 0) { showToast('请至少勾选一条需求', 'warning'); return; }

    const btns = card.querySelector('.confirm-req-btns');
    if (btns) btns.innerHTML = `<span style="color:var(--text-muted);font-size:12px">⏳ 创建中 (0/${toCreate.length})...</span>`;
    card.querySelectorAll('input[type=checkbox]').forEach(cb => cb.disabled = true);

    let created = 0, failed = 0;
    const pid=projectState.currentProjectId;
    for (const req of toCreate) {
        try {
            if(projectState.currentProjectId!==pid)return;
            const result=await api(`/projects/${pid}/chat/confirm-create-requirement`, {
                method: 'POST',
                body: { title: req.title, description: req.description, priority: req.priority || 'medium', images: [], paused: true },
            });
            invalidateCanvasOverview(pid,result.requirement_id);
            created++;
            if (btns) btns.innerHTML = `<span style="color:var(--text-muted);font-size:12px">⏳ 创建中 (${created}/${toCreate.length})...</span>`;
        } catch (e) {
            failed++;
        }
    }

    card.style.borderLeftColor = failed > 0 ? 'var(--warning)' : 'var(--success)';
    card.querySelector('.action-title').textContent = failed > 0
        ? `⚠️ 已创建 ${created} 条，${failed} 条失败`
        : `✅ 已创建 ${created} 条需求`;
    if (btns) controls.mount(btns, `<span class="action-link" ${controls.click(() => switchTab('requirements'))}>查看需求列表 →</span>`);
    showToast(`已创建 ${created} 条需求${failed > 0 ? `，${failed} 条失败` : ''}`, failed > 0 ? 'warning' : 'success');
    setTimeout(() => {
        if (typeof loadRequirements === 'function') loadRequirements();
        if (typeof refreshBoard === 'function') refreshBoard();
    }, 500);
}

/** 用户取消创建需求 */
function doCancelRequirement(cardId) {
    const card = document.getElementById(cardId);
    if (!card) return;
    card.style.opacity = '0.5';
    card.querySelector('.action-title').textContent = '✗ 已取消';
    const btns = card.querySelector('.confirm-req-btns');
    if (btns) btns.remove();
    const msgId = card.dataset.messageId || '';
    if (msgId) patchActionState(msgId, 'cancelled', { at: new Date().toISOString() });
}

/** 加载项目组装预览（v0.17 Phase C'）。安静失败，preview 不可用不应阻塞创建 */
async function loadProjectAssemblyPreview(cardId, traits) {
    const previewDiv = document.getElementById(`preview_${cardId}`);
    if (!previewDiv) return;
    try {
        const resp = await requestRaw('/api/projects/preview-assembly', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ traits: traits || [], ticket_type: 'feature' }),
        });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const data = await resp.json();
        const cfg = data.effective_config || {};
        const stages = (cfg.sop && cfg.sop.stages) || [];
        const skillsFlat = [];
        for (const [ag, sks] of Object.entries(cfg.skills_by_agent || {})) {
            for (const s of (sks || [])) skillsFlat.push(`${ag}→${s.id}`);
        }
        const mcps = (cfg.mcps || []).filter(m => m.applicable_to_traits);
        const warnings = data.warnings || [];
        const suggestions = data.suggestions || [];

        previewDiv.innerHTML = `
            <div style="color:var(--primary-light); font-weight:600; margin-bottom:4px;">🔮 预计组装</div>
            <div><strong>SOP 流程</strong>（${stages.length} 阶段）：${stages.map(s => escapeHtml(s.name || s.id)).join(' → ')}</div>
            ${(cfg.sop && cfg.sop.fragments_activated && cfg.sop.fragments_activated.length)
                ? `<div style="color:var(--text-muted); margin-top:2px;">激活 fragments: ${cfg.sop.fragments_activated.map(f => escapeHtml(f)).join(', ')}</div>` : ''}
            ${skillsFlat.length
                ? `<div style="margin-top:4px;"><strong>Skill 注入</strong>：${skillsFlat.map(s => `<code style="font-size:10px;background:var(--bg-elevated);padding:1px 5px;border-radius:3px;margin-right:3px;">${escapeHtml(s)}</code>`).join('')}</div>`
                : '<div style="color:var(--text-muted); margin-top:4px;">Skill：无（项目类型无匹配 skill）</div>'}
            ${mcps.length
                ? `<div style="margin-top:4px;"><strong>MCP</strong>: ${mcps.map(m => escapeHtml(m.name)).join(', ')}</div>` : ''}
            ${warnings.length
                ? `<div style="color:var(--warning); margin-top:4px;">⚠️ ${warnings.map(w => escapeHtml(w)).join('; ')}</div>` : ''}
            ${suggestions.length
                ? `<div style="color:var(--text-muted); margin-top:4px; font-size:11px;">💡 ${suggestions.map(s => escapeHtml(s.hint)).join(' / ')}</div>` : ''}
        `;
    } catch (e) {
        previewDiv.innerHTML = `<div style="color:var(--text-muted); font-size:11px;">预览不可用 (${escapeHtml(e.message)})</div>`;
    }
}

/** 用户确认创建项目（全局聊天） */
async function doConfirmProject(cardId) {
    const controls = createRenderActions();
    const card = document.getElementById(cardId);
    if (!card) return;
    if (card.dataset.confirming === '1') return;
    card.dataset.confirming = '1';
    const nameInput = document.getElementById(`projName_${cardId}`);
    const name = (nameInput ? nameInput.value.trim() : '') || card.dataset.name || '';
    const description = card.dataset.description || '';
    const tech_stack = card.dataset.techStack || '';
    const git_remote_url = card.dataset.gitRemoteUrl || '';
    const local_repo_path = card.dataset.localRepoPath || '';
    let traits = [];
    try { traits = JSON.parse(card.dataset.traits || '[]'); } catch { traits = []; }
    let extra_paths = [];
    try { extra_paths = JSON.parse(card.dataset.extraPaths || '[]'); } catch { extra_paths = []; }
    const preset_id = card.dataset.presetId || null;
    // 读取用户勾选的 Pack
    const selectedPacks = Array.from(card.querySelectorAll(`input[name="pack_${cardId}"]:checked`))
        .map(cb => cb.value);
    // 读取用户选择的模式
    const modeRadio = card.querySelector(`input[name="mode_${cardId}"]:checked`);
    const mode = modeRadio ? modeRadio.value : (card.dataset.mode || 'auto');
    const btns = card.querySelector('.confirm-req-btns');
    if (btns) btns.innerHTML = '<span style="color:var(--text-muted);font-size:12px">⏳ 创建中…</span>';
    try {
        const result = await api('/chat/confirm-create-project', {
            method: 'POST',
            body: { name, description, tech_stack, git_remote_url, local_repo_path, traits, preset_id: preset_id || null, mode, extra_paths, selected_packs: selectedPacks },
        });
        card.style.borderLeftColor = 'var(--success)';
        card.querySelector('.action-title').textContent = '✅ 项目已创建';
        const ucp = result.ucp_deploy;
        const ucpHint = ucp?.installed
            ? `<div class="confirm-ucp-hint" style="margin-top:6px;font-size:12px;color:var(--text-muted)">${escHtml(ucp.message || 'UCP 插件已部署')}</div>`
            : '';
        if (btns) {
            controls.mount(btns, `${ucpHint}<span class="action-link" ${controls.click(() => showProjectDetail(result.project_id || ''))}>进入项目 →</span>`);
        }
        const toastExtra = ucp?.installed ? ` · ${ucp.message || 'UCP 已部署'}` : '';
        showToast(`项目「${result.name || name}」已创建（${mode === 'manual' ? '手动挡' : '自动挡'}）${toastExtra}`, 'success');

        const msgId = card.dataset.messageId || '';
        if (msgId) {
            patchActionState(msgId, 'executed', {
                project_id: result.project_id || '',
                name: result.name || name,
                at: new Date().toISOString(),
            });
        }

        if (typeof loadProjects === 'function') loadProjects();
        setTimeout(() => {
            if (result.project_id && typeof showProjectDetail === 'function') {
                showProjectDetail(result.project_id);
                if (result.auto_next && typeof runAutoNextAfterProjectCreated === 'function') {
                    runAutoNextAfterProjectCreated(result.project_id, result.auto_next);
                }
            }
        }, 1200);
    } catch (e) {
        card.dataset.confirming = '0';
        card.style.borderLeftColor = 'var(--danger, var(--ads-c-ea4a5a))';
        card.querySelector('.action-title').textContent = '⚠️ 创建失败';
        if (btns) btns.innerHTML = `<span style="color:var(--danger);font-size:12px">${escHtml(e.message)}</span>`;
    }
}

/** 用户取消创建项目 */
function doCancelProject(cardId) {
    const card = document.getElementById(cardId);
    if (!card) return;
    card.style.opacity = '0.5';
    card.querySelector('.action-title').textContent = '✗ 已取消';
    const btns = card.querySelector('.confirm-req-btns');
    if (btns) btns.remove();
}

function _buildChatBubbleToolbarHtml(controls, projectId = projectState.currentProjectId) {
    return `<div class="chat-bubble-toolbar">
            <button class="chat-bubble-tool-btn" ${controls.click((_event, node) => copyChatBubble(node))} title="复制内容">
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 01-2-2V4a2 2 0 012-2h9a2 2 0 012 2v1"/></svg>
                复制
            </button>
            <button class="chat-bubble-tool-btn" ${controls.click((_event, node) => saveChatBubbleToFile(node))} title="下载为本地 Markdown 文件">
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15v4a2 2 0 01-2 2H5a2 2 0 01-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
                保存为文件
            </button>
            ${projectId ? `<button class="chat-bubble-tool-btn" ${controls.click((_event, node) => saveChatBubbleToRepo(node))} title="保存为 Markdown 文件到项目仓库">
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M19 21H5a2 2 0 01-2-2V5a2 2 0 012-2h11l5 5v11a2 2 0 01-2 2z"/><polyline points="17 21 17 13 7 13 7 21"/><polyline points="7 3 7 8 15 8"/></svg>
                保存到仓库
            </button>` : ''}
           </div>`;
}

export {
    _buildAnyActionCardHtml,
    _buildChatBubbleToolbarHtml,
    _buildConfirmVideoGateCardHtml,
    _chatThinkingAppend,
    _chatThinkingFinish,
    _extractCliToolName,
    _renderConfirmProjectCard,
    _updateCliThinkingStep,
    appendChatBubble,
    appendGroupAgentBubble,
    createThinkingContext,
    sendChatMessage,
};
