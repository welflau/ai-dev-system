import { API } from '../app.js';
import { getStatusLabel, showToast } from './agents.js';
import { api, requestRaw } from './api.js';
import { appendGroupAgentBubble } from './chat-compose.js';
import { _linkifyErrors, formatChatContent, openRepoFileFromChat } from './chat-files.js';
import { _appendGroupError, _renderGroupWelcome, _sessionApiBase, newChatSession } from './chat-sessions.js';
import { setChatMode } from './chat-panel.js';
import { _AGENT_MENTIONS, getStatusColor, scrollChatToBottom } from './commands.js';
import { createRenderActions } from './dom/list-controls.js';
import { escapeHtml } from './dom/text.js';
import { _CLI_ICONS, showAgentLlmConfigModal } from './model-settings.js';
import { chatState } from './state.js';
import { _TOOL_LABELS } from './tool-labels.js';
import { formatTime } from './workspace-files.js';

// ==================== 多 Agent 群聊黑板（Phase 1）====================

   // 黑板群聊默认开启（无开关）
   // 当前群聊会话 ID：黑板按它隔离（一场群聊共享一块黑板）
      // 🆕 新话题开关：点亮后下一条消息强制开新话题

/** 切换「下一条消息强制开新话题」开关 */
function toggleForceNewTopic() {
    chatState.forceNewTopicNext = !chatState.forceNewTopicNext;
    const btn = document.getElementById('forceNewTopicBtn');
    if (btn) {
        btn.style.background = chatState.forceNewTopicNext ? '#d2a8ff30' : 'transparent';
        btn.style.borderRadius = '50%';
    }
    showToast(chatState.forceNewTopicNext ? '下一条消息将强制开新话题' : '已取消强制新话题', 'info');
}

/** 群聊会话：没开就开一场新的（黑板按 session 隔离，新群聊=新黑板） */
async function _ensureGroupSession() {
    if (chatState.currentGroupSessionId) return chatState.currentGroupSessionId;
    const owner = chatState.activeSend;
    let id;
    try {
        // source='group'：AI助手 的历史加载/最近会话回退要排除群聊会话
        const data = await api(`${_sessionApiBase()}/sessions`, { method: 'POST', body: { source: 'group' } });
        id = data.id;
    } catch (e) {
        id = 'group-' + Date.now();
    }
    if (owner === chatState.activeSend) chatState.currentGroupSessionId = id;
    return id;
}

/** 「＋」按钮统一入口：群聊 Tab 新建群聊，其余 Tab 新建对话 */
function onNewChatClick() {
    if (chatState.chatMode === 'group') startNewGroupChat();
    else newChatSession();
}

/** 开新群聊：清空群聊消息 + 黑板，下次发送用全新黑板 */
function startNewGroupChat() {
    chatState.currentGroupSessionId = null;
    chatState.chatHistory = [];
    const groupContainer = document.getElementById('groupChatMessages');
    if (groupContainer) groupContainer.innerHTML = '';
    const sidebar = document.getElementById('groupBoardSidebar');
    if (sidebar) sidebar.innerHTML = '';
    _applyGroupBoardPlacement();
    _renderGroupWelcome();   // 直接显示欢迎页，不走还原（否则会把旧群聊又加载回来）
    showToast('已开启新群聊，黑板从空开始', 'info');
}

/** 文本 2-gram 切分（中英混合，去标点），供验收点覆盖度启发式匹配用 */
function _bigrams(s) {
    const cleaned = (s || '').toLowerCase().replace(/[^\u4e00-\u9fa5a-z0-9]/g, '');
    const grams = [];
    for (let i = 0; i < cleaned.length - 1; i++) grams.push(cleaned.slice(i, i + 2));
    return grams;
}

/** 验收点是否被某组黑板条目覆盖：≥40% 的 2-gram 命中即视为覆盖 */
function _criterionCovered(criterion, texts) {
    if (!criterion) return false;
    const grams = _bigrams(criterion);
    if (!grams.length) return false;
    const joined = texts.join(' ').toLowerCase();
    let hit = 0;
    for (const g of grams) if (joined.includes(g)) hit++;
    return hit >= Math.max(1, Math.ceil(grams.length * 0.4));
}

/** 验收点完成度：已达成条数（对 decisions 内容做覆盖匹配） */
function _countDone(ac, decisions) {
    if (!ac || !ac.length) return 0;
    const texts = (decisions || []).map(d => (d && d.content) || '');
    return ac.filter(c => _criterionCovered(c, texts)).length;
}

/** 归档话题节点 → 一行（标题 + 完成度），点开看分区 */
function _renderTopicNodeHtml(controls, n) {
    const g = (n && n.goal) || {};
    const ac = g.acceptance_criteria || [];
    const decisions = (n && n.decisions) || [];
    const done = _countDone(ac, decisions);
    const title = (n && n.title) || g.goal || '（未命名话题）';
    const progress = ac.length ? ` <span style="opacity:.55;">${done}/${ac.length}</span>` : '';
    const body = (ac.length || decisions.length)
        ? `<div class="board-node-body">
            ${g.goal ? `<div class="board-item" style="font-weight:600;">${escapeHtml(g.goal)}</div>` : ''}
            ${ac.map(c => {
                const ok = _criterionCovered(c, decisions.map(d => (d && d.content) || ''));
                return `<div class="board-item">${ok ? '✅' : '⬜'} ${escapeHtml(c)}</div>`;
            }).join('')}
            ${decisions.map(d => `<div class="board-item">· ${escapeHtml(d.content || '')}</div>`).join('')}
        </div>`
        : '';
    return `<div class="board-node">
        <div class="board-node-title" ${controls.click((_event, node) => node.parentElement.classList.toggle('open'))}>
            <span>${ac.length && done === ac.length ? '✅' : '📌'} ${escapeHtml(title)}</span>${progress}
        </div>${body}</div>`;
}

/** 黑板快照 → 摘要 HTML（当前话题展开 + 归档话题分支折叠） */
function _renderBoardSummary(controls, board) {
    if (!board) return '（黑板为空）';
    const sections = [
        ['proposals', '提案'], ['open_questions', '分歧'], ['decisions', '共识'], ['artifacts', '产物'],
    ];
    let html = '';
    // 目标区块：当前讨论目标 + 验收点（带完成度标记）
    const goal = board.goal;
    if (goal && goal.goal) {
        html += `<div class="board-sec" style="color:var(--ads-c-d2a8ff);">🎯 当前话题</div>`;
        html += `<div class="board-item" style="font-weight:600;">${escapeHtml(goal.goal)}</div>`;
        const ac = goal.acceptance_criteria || [];
        if (ac.length) {
            const _decisions = (board.decisions || []).map(d => (d && d.content) || '');
            const _proposals = [...(board.proposals || []), ...(board.facts || [])].map(d => (d && d.content) || '');
            html += ac.map(c => {
                let mark;
                if (_criterionCovered(c, _decisions)) mark = '<span style="color:var(--ads-c-3fb950);">✅</span>';
                else if (_criterionCovered(c, _proposals)) mark = '<span style="color:var(--ads-c-e6a817);">🔶</span>';
                else mark = '<span style="opacity:.4;">⬜</span>';
                return `<div class="board-item">${mark} ${escapeHtml(c)}</div>`;
            }).join('');
        }
    }
    // 归档话题分支（折叠，点开看该话题的目标/验收/共识）
    const nodes = board.topic_nodes || [];
    if (nodes.length) {
        html += `<div class="board-sec">话题分支（${nodes.length}）</div>`;
        html += nodes.slice(-8).slice().reverse().map(n => _renderTopicNodeHtml(controls, n)).join('');
    }
    let any = !!(nodes.length || (goal && goal.goal) || board.topic);
    for (const [key, label] of sections) {
        const items = board[key] || [];
        if (!items.length) continue;
        any = true;
        html += `<div class="board-sec">${label}</div>`;
        html += items.map(it =>
            `<div class="board-item">· [${escapeHtml(it.agent || '?')}] ${escapeHtml(it.content || '')}</div>`
        ).join('');
    }
    if (!any) return '（黑板为空，等待 Agent 写入…）';
    return html;
}

/** 群聊黑板侧栏显隐：全屏 + 群聊模式 + 侧栏有黑板卡 三者同时满足才显示左侧栏 */
function _applyGroupBoardPlacement() {
    const sidebar = document.getElementById('groupBoardSidebar');
    const show = chatState.chatMode === 'group' && chatState.chatFullscreen && sidebar && sidebar.children.length > 0;
    document.body.classList.toggle('chat-board-left', !!show);
}

/** Agent 可点击头像（点击打开该 Agent 的模型配置弹窗，与 AI 助手头像行为一致） */
function _agentAvatarClickable(controls, agentName, emoji, color, size = 14) {
    return `<span class="agent-avatar-clickable" title="${escapeHtml(agentName)} · 点击配置模型"
        ${controls.click(event => { event.stopPropagation(); showAgentLlmConfigModal(agentName); })}
        style="cursor:pointer;display:inline-flex;align-items:center;justify-content:center;flex-shrink:0;
               width:${size + 10}px;height:${size + 10}px;border-radius:50%;
               background:${color}20;border:1px solid ${color}40;color:${color};font-size:${size}px;">${emoji}</span>`;
}

/** Agent 显示信息（emoji/颜色），取自 @mention 配置，与后端 _AGENT_CONFIG 对齐 */
function _agentDisplayInfo(agentName) {
    return _AGENT_MENTIONS.find(a => a.name === agentName)
        || { name: agentName, emoji: '🤖', color: '#888' };
}

/** 按全屏状态把黑板卡在「左侧栏」和「消息流内联」之间搬移（进出全屏、发新黑板时调用） */
function _syncGroupBoardPlacement() {
    const sidebar = document.getElementById('groupBoardSidebar');
    const groupContainer = document.getElementById('groupChatMessages');
    if (!sidebar || !groupContainer) return;
    if (chatState.chatFullscreen) {
        // 全屏：消息流里最后一块黑板挪进侧栏（旧黑板清掉，不堆叠）
        const cards = groupContainer.querySelectorAll(':scope > .group-board-card');
        if (cards.length) {
            sidebar.innerHTML = '';
            sidebar.appendChild(cards[cards.length - 1]);
        }
    } else {
        // 非全屏：侧栏里的黑板挪回消息流
        const c = sidebar.querySelector('.group-board-card');
        if (c) groupContainer.appendChild(c);
    }
    _applyGroupBoardPlacement();
}

// ==================== 群成员面板（群聊页签右键 → 成员列表） ====================

/** 群成员清单：用户（群主）+ 4 个 Agent（OrchestratorAgent 为 PM），与后端 _AGENT_CONFIG 对齐 */
function _groupMembers() {
    return [
        { name: '我（用户）', emoji: '👤', color: '#e6a817', desc: '发起讨论、最终拍板', badge: '群主' },
        ..._AGENT_MENTIONS.map(a => ({
            name: a.name, emoji: a.emoji, color: a.color, desc: a.desc,
            badge: a.name === 'OrchestratorAgent' ? 'PM' : '',
        })),
    ];
}

/** 渲染成员列表（面板打开 / 群成员变化时调用） */
function _renderGroupMembersPanel() {
    const list = document.getElementById('groupMembersList');
    const title = document.getElementById('groupMembersTitle');
    if (!list) return;
    const members = _groupMembers();
    if (title) title.textContent = `👥 群成员 · ${members.length}`;
    const controls = createRenderActions();
    controls.mount(list, members.map(m => `
        <div class="gmp-member">
            <span class="gmp-avatar" style="background:${m.color}20;border:1.5px solid ${m.color}40;">${m.emoji}</span>
            <div style="min-width:0;flex:1;">
                <div style="display:flex;align-items:center;gap:6px;">
                    <span class="gmp-name" style="color:${m.color};">${escapeHtml(m.name)}</span>
                    ${m.badge ? `<span class="gmp-badge">${escapeHtml(m.badge)}</span>` : ''}
                </div>
                ${m.desc ? `<div class="gmp-desc" title="${escapeHtml(m.desc)}">${escapeHtml(m.desc)}</div>` : ''}
            </div>
        </div>`).join(''));
}

/** 开/关群成员面板（force=true/false/缺省=切换） */
function toggleGroupMembersPanel(force) {
    const panel = document.getElementById('groupMembersPanel');
    if (!panel) return;
    const show = force !== undefined ? !!force : !document.body.classList.contains('chat-members-right');
    if (show) _renderGroupMembersPanel();
    document.body.classList.toggle('chat-members-right', show);
}

let _groupTabMenuEl = null;

function _closeGroupTabMenu() {
    _groupTabMenuEl?.remove();
    _groupTabMenuEl = null;
}

/** 群聊页签右键菜单（当前仅一项：成员列表） */
function openGroupTabMenu(event) {
    event.preventDefault();
    event.stopPropagation();   // 别冒泡到 document 的关闭监听，否则刚开的菜单立刻被关
    _closeGroupTabMenu();
    _groupTabMenuEl = document.createElement('div');
    _groupTabMenuEl.style.cssText = `position:fixed;z-index:10000;min-width:132px;
        background:var(--bg-elevated);border:1px solid var(--border);border-radius:8px;
        box-shadow:0 8px 24px rgba(0,0,0,.35);padding:4px;font-size:12px;color:var(--text);`;
    const item = document.createElement('div');
    item.textContent = '👥 成员列表';
    item.style.cssText = 'padding:7px 12px;border-radius:6px;cursor:pointer;';
    item.addEventListener('mouseenter', () => { item.style.background = 'var(--bg)'; });
    item.addEventListener('mouseleave', () => { item.style.background = 'transparent'; });
    item.addEventListener('click', () => {
        _closeGroupTabMenu();
        if (chatState.chatMode !== 'group') setChatMode('group');
        toggleGroupMembersPanel(true);
    });
    _groupTabMenuEl.appendChild(item);
    document.body.appendChild(_groupTabMenuEl);
    const rect = _groupTabMenuEl.getBoundingClientRect();
    _groupTabMenuEl.style.left = Math.max(4, Math.min(event.clientX, window.innerWidth - rect.width - 8)) + 'px';
    _groupTabMenuEl.style.top = Math.max(4, Math.min(event.clientY, window.innerHeight - rect.height - 8)) + 'px';
}

/**
 * 黑板群聊流式消费：fetch + ReadableStream。
 * 事件：board_init / agent_thought / agent_message / board_update / converge / message_done / error
 */
async function _sendGroupBoardStreaming(url, body) {
    const owner = chatState.activeSend;
    const controls = createRenderActions();
    const groupContainer = document.getElementById('groupChatMessages') || document.getElementById('chatMessages');
    document.getElementById('chatTyping')?.remove();
    chatState.chatHistory.push({ role: 'user', content: body.message });

    // 黑板卡片（live 更新）：先内联进消息流，_syncGroupBoardPlacement 会按全屏状态决定是否挪到左侧栏
    const boardCard = document.createElement('div');
    boardCard.className = 'group-board-card';
    boardCard.innerHTML = '<div class="group-board-title">🧠 黑板</div><div class="group-board-body">准备中…</div>';
    groupContainer.appendChild(boardCard);
    _syncGroupBoardPlacement();
    scrollChatToBottom();

    const _ac = new AbortController();
    let _converged = false;

    // PM 过程思考指示器：目标提炼 / PM 决策 / 与会者回复期间的空挡反馈
    let _pmThinkingEl = null;
    const _pmInfo = _agentDisplayInfo('OrchestratorAgent');
    const _showPmThinking = (text) => {
        if (!_pmThinkingEl) {
            _pmThinkingEl = document.createElement('div');
            _pmThinkingEl.className = 'group-board-pm-thinking';
            controls.mount(_pmThinkingEl, `${_agentAvatarClickable(controls, _pmInfo.name, _pmInfo.emoji, _pmInfo.color)}
                <span style="color:${_pmInfo.color};font-weight:600;">${escapeHtml(_pmInfo.name)}</span>
                <span class="pmt-text"></span>
                <span class="pm-thinking-dots"><span>·</span><span>·</span><span>·</span></span>`);
            (document.getElementById('groupChatMessages') || document.getElementById('chatMessages')).appendChild(_pmThinkingEl);
        }
        _pmThinkingEl.querySelector('.pmt-text').textContent = text;
        scrollChatToBottom();
    };
    const _hidePmThinking = () => {
        _pmThinkingEl?.remove();
        _pmThinkingEl = null;
    };

    // 与会者流式草稿：agent_stream 增量实时显示，最终气泡到达后移除
    const _agentDrafts = {};
    const _showAgentDraft = (agentName, delta) => {
        let el = _agentDrafts[agentName];
        if (!el) {
            el = document.createElement('div');
            el.className = 'group-board-draft';
            (document.getElementById('groupChatMessages') || document.getElementById('chatMessages')).appendChild(el);
            _agentDrafts[agentName] = el;
        }
        el.textContent = (el.textContent + delta).slice(-600);
        scrollChatToBottom();
    };
    const _removeAgentDraft = (agentName) => {
        _agentDrafts[agentName]?.remove();
        delete _agentDrafts[agentName];
    };
    const _clearAgentDrafts = () => {
        Object.keys(_agentDrafts).forEach(_removeAgentDraft);
    };

    try {
        const fetchResp = await requestRaw(`${API}${url}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
            signal: _ac.signal,
        });
        if (!fetchResp.ok || !fetchResp.body) {
            boardCard.remove();
            throw new Error(`HTTP ${fetchResp.status}`);
        }

        const reader = fetchResp.body.getReader();
        const decoder = new TextDecoder();
        let buf = ''; let eventName = '';

        while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            if (owner !== chatState.activeSend) continue;
            buf += decoder.decode(value, { stream: true });
            const lines = buf.split('\n');
            buf = lines.pop();
            for (const line of lines) {
                if (line.startsWith('event: ')) { eventName = line.slice(7).trim(); continue; }
                if (!line.startsWith('data: ')) continue;
                let data; try { data = JSON.parse(line.slice(6)); } catch { continue; }

                if (eventName === 'board_init') {
                    controls.mount(boardCard.querySelector('.group-board-body'), _renderBoardSummary(controls, data.board));
                } else if (eventName === 'pm_thinking') {
                    _showPmThinking(data.stage === 'goal' ? '正在提炼讨论目标' : '正在思考下一步');
                } else if (eventName === 'topic_route') {
                    _hidePmThinking();
                    // 话题路由结果：延续 / 回到旧分支 / 新话题；board 全量随事件下发，侧栏立即同步
                    if (data.board) {
                        controls.mount(boardCard.querySelector('.group-board-body'), _renderBoardSummary(controls, data.board));
                    }
                    const rel = data.relation;
                    const title = data.title || '';
                    const label = rel === 'new' ? `🆕 新话题：${title}`
                        : rel === 'resume' ? `📌 回到话题：${title}`
                        : `📌 话题：延续「${title}」`;
                    const st = document.createElement('div');
                    st.className = 'group-board-stage';
                    st.innerHTML = `<span class="gbs-badge">${escapeHtml(label)}</span><span class="gbs-line"></span>`;
                    groupContainer.appendChild(st);
                    scrollChatToBottom();
                } else if (eventName === 'pm_goal') {
                    _hidePmThinking();
                    // 讨论目标卡（置顶）
                    const g = data.goal || {};
                    const ac = (g.acceptance_criteria || []).map(c => `<div class="board-item">· ${escapeHtml(c)}</div>`).join('');
                    const gc = document.createElement('div');
                    gc.className = 'group-board-goal';
                    gc.innerHTML = `<div class="group-board-title" style="color:var(--ads-c-d2a8ff);">🎯 讨论目标</div>
                        <div class="group-board-goal-text">${escapeHtml(g.goal || '')}</div>
                        ${ac ? `<div class="board-sec">验收点</div>${ac}` : ''}`;
                    groupContainer.appendChild(gc);
                    scrollChatToBottom();
                } else if (eventName === 'pm_action') {
                    _hidePmThinking();
                    // PM 决策过程行：实际 Agent + action + targets + reason
                    const actLabel = { ask: '发问', summarize: '小结', conclude: '收敛' }[data.action] || data.action;
                    const targets = (data.targets || []).length
                        ? ' @' + data.targets.map(t => t.replace('Agent', '')).join('、')
                        : '';
                    const q = data.question ? `：${escapeHtml(data.question)}` : '';
                    const r = data.reason ? ` <span style="opacity:.6;">（${escapeHtml(data.reason.slice(0, 60))}）</span>` : '';
                    const st = document.createElement('div');
                    st.className = 'group-board-stage';
                    controls.mount(st, `${_agentAvatarClickable(controls, _pmInfo.name, _pmInfo.emoji, _pmInfo.color, 12)}
                        <span class="gbs-badge gbs-badge-pm">${escapeHtml(_pmInfo.name)} · ${escapeHtml(actLabel)}${targets}</span>
                        <span class="gbs-line"></span>`);
                    groupContainer.appendChild(st);
                    if (q) {
                        const ql = document.createElement('div');
                        ql.className = 'group-board-thought';
                        ql.innerHTML = `${q}${r}`;
                        groupContainer.appendChild(ql);
                    }
                    scrollChatToBottom();
                } else if (eventName === 'pm_summary') {
                    _hidePmThinking();
                    // 讨论小结卡（追加）
                    const sc = document.createElement('div');
                    sc.className = 'group-board-summary';
                    controls.mount(sc, `<div class="group-board-title" style="color:var(--ads-c-e6a817);">📝 纪要</div><div>${formatChatContent(controls, data.summary)}</div>`);
                    groupContainer.appendChild(sc);
                    scrollChatToBottom();
                } else if (eventName === 'round_begin') {
                    _hidePmThinking();
                    _showPmThinking('与会者正在讨论');
                    // 阶段过程文字：Round N · 发散/交锋（排版类似思考过程的分组头）
                    const st = document.createElement('div');
                    st.className = 'group-board-stage';
                    st.innerHTML = `<span class="gbs-badge">Round ${data.round} · ${escapeHtml(data.label)}</span><span class="gbs-line"></span>`;
                    groupContainer.appendChild(st);
                    scrollChatToBottom();
                } else if (eventName === 'converge_begin') {
                    _hidePmThinking();
                    _showPmThinking('正在收敛');
                    const st = document.createElement('div');
                    st.className = 'group-board-stage';
                    st.innerHTML = `<span class="gbs-badge" style="background:#d2a8ff22;color:var(--ads-c-d2a8ff);border-color:#d2a8ff55;">🎯 收敛</span><span class="gbs-line"></span>`;
                    groupContainer.appendChild(st);
                    scrollChatToBottom();
                } else if (eventName === 'agent_stream') {
                    // 与会者流式草稿：思考/正文增量
                    _showAgentDraft(data.agent, data.delta || '');
                } else if (eventName === 'agent_thought') {
                    _hidePmThinking();
                    _removeAgentDraft(data.agent);
                    const t = document.createElement('div');
                    t.className = 'group-board-thought';
                    t.innerHTML = `<span style="color:${escapeHtml(data.color)};font-weight:600;">${escapeHtml(data.emoji)} ${escapeHtml(data.agent)}</span> 思考：${escapeHtml(data.thought)}`;
                    groupContainer.appendChild(t);
                    scrollChatToBottom();
                } else if (eventName === 'agent_message') {
                    _removeAgentDraft(data.agent);
                    appendGroupAgentBubble(data.agent, data.emoji, data.color, data.content);
                } else if (eventName === 'board_update') {
                    controls.mount(boardCard.querySelector('.group-board-body'), _renderBoardSummary(controls, data.board));
                } else if (eventName === 'converge') {
                    _hidePmThinking();
                    _converged = true;
                    const c = document.createElement('div');
                    c.className = 'group-board-converge';
                    controls.mount(c, `<div class="group-board-title" style="color:var(--ads-c-d2a8ff);">🎯 收敛结论</div><div>${formatChatContent(controls, data.content)}</div>`);
                    groupContainer.appendChild(c);
                    chatState.chatHistory.push({ role: 'assistant', content: data.content });
                } else if (eventName === 'message_done') {
                    if (!_converged && data.full_text) {
                        const c = document.createElement('div');
                        c.className = 'group-board-converge';
                        controls.mount(c, `<div class="group-board-title" style="color:var(--ads-c-d2a8ff);">🎯 收敛结论</div><div>${formatChatContent(controls, data.full_text)}</div>`);
                        groupContainer.appendChild(c);
                    }
                } else if (eventName === 'error') {
                    _hidePmThinking();
                    _appendGroupError(groupContainer, data.message);
                }
            }
        }
    } catch (err) {
        if (owner !== chatState.activeSend) return;
        if (err.name !== 'AbortError') {
            _appendGroupError(groupContainer, err.message || err);
        }
    }
    if (owner !== chatState.activeSend) return;
    _hidePmThinking();
    _clearAgentDrafts();
    scrollChatToBottom();
}

/**
 * SSE 实时追加到工单 Feed
 */
function appendToTicketFeed(logData) {
    const controls = createRenderActions();
    if (!logData.ticket_id) return;
    const section = document.getElementById(`ticket-section-${logData.ticket_id}`);
    if (!section) return;

    let msgArea = section.querySelector('.ticket-section-messages');
    if (!msgArea) return;

    const actionLabel = {assign:'接单', complete:'完成', accept:'验收通过', reject:'验收不通过', error:'异常', start:'开始', tool_done:'🔧 工具完成', thought_done:'完成'}[logData.action] || logData.action;
    let detail = '';
    let outputSummary = '';
    let errorsRaw = '';
    if (logData.detail) {
        try {
            const d = typeof logData.detail === 'string' ? JSON.parse(logData.detail) : logData.detail;
            detail = d.message || '';
            outputSummary = d.output_summary || '';
            errorsRaw = d.errors_summary || '';
        } catch { detail = ''; }
    }

    const hasDrill = !!(outputSummary || errorsRaw);
    const drillId = hasDrill ? `feed-drill-${Math.random().toString(36).slice(2)}` : '';
    const drillHtml = hasDrill ? `
        <div id="${drillId}" style="display:none;margin-top:4px;padding:6px 8px;background:var(--bg);border-radius:4px;font-size:10px;color:var(--text-muted);">
            ${errorsRaw ? (() => { try { return JSON.parse(errorsRaw).slice(0,5).map(e => `<div style="color:var(--ads-c-ef4444);">${escapeHtml(e.file||'')}${e.line?':'+e.line:''} ${escapeHtml(e.msg||'')}</div>`).join(''); } catch { return ''; } })() : ''}
            ${outputSummary ? `<pre style="margin:4px 0 0;white-space:pre-wrap;max-height:160px;overflow-y:auto;">${escapeHtml(outputSummary.slice(-800))}</pre>` : ''}
        </div>` : '';

    const logEl = document.createElement('div');
    logEl.className = 'ticket-feed-log-entry';
    if (logData.id) {
        if (msgArea.querySelector('[data-log-id="'+CSS.escape(logData.id)+'"]')) return;
        logEl.dataset.logId = logData.id;
    }
    controls.mount(logEl, `<span class="log-agent">${escapeHtml(logData.agent_type || 'System')}</span> <span class="log-action">${escapeHtml(actionLabel)}</span> ${detail ? '<span class="log-msg">'+escapeHtml(detail.substring(0,80))+'</span>' : ''} ${hasDrill ? `<a style="font-size:10px;color:var(--primary);cursor:pointer;margin-left:4px;" ${controls.click(event => { event.stopPropagation(); const el=document.getElementById(drillId); if(el)el.style.display=el.style.display==='none'?'':'none'; })}>详情 ▾</a>` : ''} <span class="log-time">${formatTime(logData.created_at)}</span>${drillHtml}`);
    msgArea.appendChild(logEl);

    // 更新 section header 的状态
    if (logData.to_status) {
        const statusEl = section.querySelector('.ticket-section-status');
        if (statusEl) statusEl.textContent = getStatusLabel(logData.to_status);
        const dotEl = section.querySelector('.job-status-dot');
        if (dotEl) dotEl.style.background = getStatusColor(logData.to_status);
    }
}

/**
 * 打开/关闭 feed 里 agent 消息/评论的行内评论输入框
 */
function _toggleTicketBubble(bubbleId, btn) {
    const controls = createRenderActions();
    const bubble = document.getElementById(bubbleId);
    if (!bubble) return;
    if (bubble._fullRawContent && !bubble._fullRendered) {
        controls.mount(bubble, formatChatContent(controls, bubble._fullRawContent));
        bubble._fullRendered = true;
    }
    const collapsed = bubble.classList.toggle('tfc-bubble-collapsed');
    btn.textContent = collapsed ? '展开 ▾' : '收起 ▴';
}

function _openFeedReplyBox(btn, ticketId) {
    const controls = createRenderActions();
    // 锚点：.chat-msg（LLM 对话）、.tfc-reply（子回复）、.ticket-feed-comment（顶层评论）
    const anchor = btn.closest('.chat-msg') || btn.closest('.tfc-reply') || btn.closest('.ticket-feed-comment');
    if (!anchor) return;
    let box = anchor.nextElementSibling;
    if (box && box.classList.contains('tfc-inline-reply-box')) {
        box.style.display = box.style.display === 'none' ? '' : 'none';
        if (box.style.display !== 'none') box.querySelector('textarea')?.focus();
        return;
    }
    box = document.createElement('div');
    box.className = 'tfc-inline-reply-box';
    controls.mount(box, `
        <textarea placeholder="输入评论，Agent 执行时将优先遵循…" rows="2"></textarea>
        <div class="tfc-inline-reply-actions">
            <button class="btn btn-sm btn-primary comment-send-btn" ${controls.click((_event, node) => _submitFeedReply(node, ticketId))}>发送</button>
            <button class="btn btn-sm" ${controls.click((_event, node) => node.closest('.tfc-inline-reply-box').style.display='none')}>取消</button>
        </div>`);
    box.querySelector('textarea').addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            _submitFeedReply(box.querySelector('.comment-send-btn'), ticketId);
        }
    });
    anchor.after(box);
    box.querySelector('textarea').focus();
}

async function _submitFeedReply(btn, ticketId) {
    const box = btn.closest('.tfc-inline-reply-box');
    if (!box) return;
    const ta = box.querySelector('textarea');
    const content = ta ? ta.value.trim() : '';
    if (!content) return;
    btn.disabled = true;
    try {
        await api(`/tickets/${ticketId}/comments`, { method: 'POST', body: { content } });
        ta.value = '';
        box.style.display = 'none';
        showToast('评论已发送', 'success');
    } catch (e) {
        showToast(e.message || '发送失败', 'error');
    } finally {
        btn.disabled = false;
    }
}

/**
 * SSE comment_added → 实时追加评论气泡到工单对话面板对应 section
 */
function _appendCommentToTicketFeed(data) {
    const section = document.getElementById(`ticket-section-${data.ticket_id}`);
    if (!section) return;
    const msgArea = section.querySelector('.ticket-section-messages');
    if (!msgArea) return;

    // 问/答一律追加独立聊天气泡（不再嵌进父评论的 replies 区）
    const commentData = {
        id: data.comment_id || data.id || ('sse-' + Date.now()),
        ticket_id: data.ticket_id || '',
        author: data.author || '',
        author_type: data.author_type || 'agent',
        content: data.content || '',
        phase: data.phase || null,
        created_at: data.created_at || new Date().toISOString(),
        replies: [],
    };
    msgArea.appendChild(_buildTicketCommentEl(commentData));
    msgArea.scrollTop = msgArea.scrollHeight;
}

/**
 * 工单对话 assistant 头像：显示该次 LLM 调用的实际模型（不依赖全局配置）
 */
/** 构建编排事件气泡（ticket_logs 来源，非 LLM 对话） */
function _buildTicketEventEl(msg) {
    const controls = createRenderActions();
    const ACTION_LABELS = {
        assign:               { icon: '📋', label: '接单开始处理', compact: true },
        complete:             { icon: '✅', label: '阶段完成', compact: true },
        thought_start:        { icon: '✦', label: 'LLM 推理开始', compact: true },
        react_tool:           { icon: '🔧', label: '工具调用', compact: false },  // 工具调用含输出，不 compact
        thought_done:         { icon: '✦', label: 'LLM 推理完成', compact: false },
        tool_start:           { icon: '🔧', label: '本地工具执行', compact: true },
        tool_done:            { icon: '🔧', label: '本地工具完成', compact: false },
        react_tool:           { icon: '🔧', label: '工具调用', compact: false },
        skill_step_done:      { icon: '✅', label: '步骤完成', compact: false },
        planning_done:        { icon: '📋', label: '规划完成', compact: false },
        architecture_done:    { icon: '🏗', label: '架构完成', compact: false },
        openspec_propose:     { icon: '📐', label: 'OpenSpec Propose 完成', compact: false },
        openspec_propose_started: { icon: '📐', label: 'OpenSpec Propose 启动', compact: false },
        openspec_propose_partial: { icon: '📐', label: 'OpenSpec Propose 部分完成', compact: false },
        openspec_artifact:    { icon: '📐', label: 'OpenSpec 单件已生成', compact: true },
        openspec_apply_started: { icon: '📐', label: 'OpenSpec Apply 启动', compact: false },
        openspec_apply:       { icon: '📐', label: 'OpenSpec Apply 完成', compact: false },
        openspec_apply_partial: { icon: '📐', label: 'OpenSpec Apply 部分完成', compact: false },
        openspec_apply_failed: { icon: '📐', label: 'OpenSpec Apply 失败', compact: false },
        openspec_verify:      { icon: '📐', label: 'OpenSpec Verify 通过', compact: false },
        phase_reset:          { icon: '🔄', label: '阶段重置', compact: true },
        change_detected:      { icon: '🔍', label: '变更检测', compact: true },
        milestone_architecture:{ icon: '🔧', label: '架构里程碑', compact: true },
    };

    const meta = ACTION_LABELS[msg.event_type] || { icon: '•', label: msg.event_type, compact: true };
    const agentColor = { PlannerAgent:'#a855f7', ArchitectAgent:'#3b82f6', DevAgent:'#10b981',
                         TestAgent:'#f59e0b', ReviewAgent:'#ec4899', DeployAgent:'#ef4444' }[msg.agent_type] || '#8b949e';

    // compact 条目：单行事件卡（assign、start 等无内容的）
    if (meta.compact && !msg.summary && !msg.output_summary) {
        const el = document.createElement('div');
        el.className = 'tkt-event-compact';
        el.dataset.logId = msg.id || '';   // 时间轴的「💬 对话」链接靠它定位（msg.id = ticket_logs.id）
        el.style.cssText = `display:flex;align-items:center;gap:6px;padding:3px 8px;margin:2px 0;font-size:11px;color:var(--text-muted);`;
        const statusArrow = (msg.from_status && msg.to_status)
            ? ` <span style="opacity:.5;">${escapeHtml(msg.from_status)} → ${escapeHtml(msg.to_status)}</span>` : '';
        el.innerHTML = `
            <span style="color:${agentColor};font-weight:600;min-width:80px;">${escapeHtml(msg.agent_type)}</span>
            <span style="opacity:.6;">${meta.icon} ${escapeHtml(meta.label)}</span>
            ${statusArrow}
            <span style="margin-left:auto;opacity:.4;">${formatTime(msg.created_at)}</span>`;
        return el;
    }

    // 详情条目：带内容的气泡卡
    const expandId = `tke-${Math.random().toString(36).slice(2)}`;
    const hasExpand = !!(msg.output_summary || msg.errors_summary);
    let errHtml = '';
    if (msg.errors_summary) {
        try {
            const errs = JSON.parse(msg.errors_summary);
            errHtml = errs.slice(0,5).map(e =>
                `<div style="color:var(--ads-c-ef4444);font-size:10px;">${_linkifyErrors(controls, `${e.file||''}${e.line?':'+e.line:''} ${e.msg||''}`)}</div>`
            ).join('');
        } catch {}
    }
    const expandHtml = hasExpand ? `
        <div id="${expandId}" style="display:none;margin-top:6px;padding:6px 8px;background:var(--bg);border-radius:4px;">
            ${errHtml}
            ${msg.output_summary ? `<pre style="font-size:10px;margin:4px 0 0;white-space:pre-wrap;max-height:200px;overflow-y:auto;">${_linkifyErrors(controls, msg.output_summary.slice(-1000))}</pre>` : ''}
        </div>` : '';

    const filesHtml = (msg.files || []).length > 0
        ? `<div style="margin-top:4px;">${(msg.files).map(f => {
            const base = String(f).replace(/\\/g, '/').split('/').pop();
            return `<span class="artifact-badge" draggable="true" data-file-path="${escapeHtml(f)}" title="${escapeHtml(f)}" ${controls.click(() => openRepoFileFromChat(f))} style="cursor:pointer;">📄 ${escapeHtml(base)}</span>`;
          }).join(' ')}</div>` : '';

    const el = document.createElement('div');
    el.className = 'tkt-event-card';
    el.dataset.logId = msg.id || '';   // 同上：时间轴跳转的锚点
    el.style.cssText = `margin:4px 0;padding:8px 10px;background:var(--bg-elevated);border-radius:6px;border-left:3px solid ${agentColor}40;`;
    controls.mount(el, `
        <div style="display:flex;align-items:center;gap:6px;margin-bottom:${msg.summary ? '4px' : '0'};">
            <span style="color:${agentColor};font-weight:600;font-size:11px;">${escapeHtml(msg.agent_type)}</span>
            <span class="log-action" style="font-size:10px;">${meta.icon} ${escapeHtml(meta.label)}</span>
            ${hasExpand ? `<a style="font-size:10px;color:var(--primary);cursor:pointer;margin-left:auto;" ${controls.click(() => { const e=document.getElementById(expandId); if(e)e.style.display=e.style.display==='none'?'':'none'; })}>详情 ▾</a>` : ''}
            <span style="font-size:10px;opacity:.4;${hasExpand?'':'margin-left:auto;'}">${formatTime(msg.created_at)}</span>
        </div>
        ${msg.summary ? `<div style="font-size:12px;color:var(--text-secondary);">${escapeHtml(msg.summary)}</div>` : ''}
        ${filesHtml}
        ${expandHtml}`);
    return el;
}

/**
 * 工单对话统一 assistant 头像（与全局 AI 助手同结构：图标 + 模型短名）。
 * - 优先用消息自带 model
 * - 无 model 时回退全局 LLM 配置（避免评论气泡掉成裸 🤖）
 */
function _buildTicketAssistantAvatar(controls, model, agentType) {
    const cfg = window._llmConfig || {};
    const isCli = cfg.api_format === 'cli';
    let rawModel = (model || '').trim();
    if (!rawModel) {
        rawModel = isCli ? (cfg.cli_model || cfg.model || '') : (cfg.model || '');
    }
    // 取短名：claude-sonnet-4-6 → sonnet-4-6，deepseek-v4-pro-ioa → v4-pro-ioa
    const modelLabel = rawModel
        .replace(/^claude-/, '').replace(/^gemini-/, '').replace(/^gpt-/, '')
        .replace(/^deepseek-/, '');
    let shortModel = modelLabel.length > 12 ? modelLabel.slice(0, 11) + '…' : modelLabel;
    // 仍无模型名时，用 Agent 名做角标，保持头像区高度一致
    if (!shortModel && agentType) {
        shortModel = String(agentType).replace(/Agent$/i, '') || agentType;
        if (shortModel.length > 10) shortModel = shortModel.slice(0, 9) + '…';
    }

    let iconHtml;
    if (rawModel.includes('claude') || (isCli && (cfg.cli_type || '').includes('claude'))) {
        const cliKey = (cfg.cli_type === 'tclaude' || cfg.cli_type === 'claude-internal')
            ? cfg.cli_type : 'claude';
        iconHtml = _CLI_ICONS[cliKey] || _CLI_ICONS['claude'];
    } else if (
        rawModel.includes('deepseek') || rawModel.includes('codebuddy')
        || (isCli && (cfg.cli_type === 'codebuddy' || !cfg.cli_type))
    ) {
        iconHtml = _CLI_ICONS['codebuddy'];
    } else if (isCli && cfg.cli_type && _CLI_ICONS[cfg.cli_type]) {
        iconHtml = _CLI_ICONS[cfg.cli_type];
    } else if (isCli) {
        iconHtml = _CLI_ICONS['custom'];
    } else {
        // API 模式：与 _buildAssistantAvatar 一致用 🤖
        iconHtml = '<span style="font-size:14px;">🤖</span>';
    }

    return `<div class="chat-avatar-wrap" title="${escapeHtml(agentType || 'AI 助手')} 模型配置（点击打开）"
                ${controls.click(event => { event.stopPropagation(); showAgentLlmConfigModal(agentType || 'ChatAssistant'); })}
                style="cursor:pointer;">
        <div class="chat-avatar-icon">${iconHtml}</div>
        ${shortModel ? `<div class="chat-avatar-model">${escapeHtml(shortModel)}</div>` : ''}
    </div>`;
}

/**
 * 构建工单对话面板中的评论气泡 DOM 元素
 */
/**
 * 单条评论 → 独立聊天气泡（user 右/紫，assistant 左），不再嵌套平铺。
 * 若带 replies，一并展开为后续气泡（DocumentFragment）。
 */
function _buildTicketCommentAsChatMsg(comment) {
    const controls = createRenderActions();
    const isHuman = comment.author_type === 'human';
    const role = isHuman ? 'user' : 'assistant';
    const el = document.createElement('div');
    el.className = `chat-msg ${role}`;
    el.dataset.commentId = comment.id || '';

    const content = comment.content || '';
    const isLong = content.length > 600;
    const bubbleId = `tbbl-${Math.random().toString(36).slice(2, 8)}`;
    const agentBadge = (!isHuman && comment.author)
        ? `<div class="chat-agent-badge">${escapeHtml(comment.author)}${comment.phase ? ' / ' + escapeHtml(comment.phase) : ''}</div>`
        : '';
    const replyBtn = !isHuman
        ? `<button class="tfc-reply-trigger" title="回复" ${controls.click((_event, node) => _openFeedReplyBox(node, comment.ticket_id || ''))}>💬</button>`
        : '';

    controls.mount(el, `
        ${isHuman
            ? '<div class="chat-msg-avatar">👤</div>'
            : _buildTicketAssistantAvatar(controls, null, comment.author || 'Agent')}
        <div class="chat-msg-content">
            ${agentBadge}
            <div class="chat-msg-bubble${isLong ? ' tfc-bubble-collapsed' : ''}" id="${bubbleId}">${formatChatContent(controls, content)}</div>
            ${isLong ? `<button class="tfc-expand-btn" ${controls.click((_event, node) => _toggleTicketBubble(bubbleId, node))}>展开 ▾</button>` : ''}
            <div class="chat-msg-time">${formatTime(comment.created_at)}${replyBtn}</div>
        </div>`);
    return el;
}

function _buildTicketCommentEl(comment) {
    // 问/答拆成独立气泡，避免「一条评论里嵌套回复」的平铺感
    const frag = document.createDocumentFragment();
    frag.appendChild(_buildTicketCommentAsChatMsg(comment));
    if (comment.replies && comment.replies.length) {
        for (const r of comment.replies) {
            if (!r.ticket_id && comment.ticket_id) r.ticket_id = comment.ticket_id;
            frag.appendChild(_buildTicketCommentAsChatMsg(r));
        }
    }
    return frag;
}

/**
 * 构建工单对话面板中的思考过程折叠块（历史 thinking steps）
 */
function _buildTicketThinkingEl(thinkingSteps, thinkingText, meta = null) {
    const controls = createRenderActions();
    const hasSteps = thinkingSteps && thinkingSteps.length > 0;
    const hasText  = thinkingText && thinkingText.trim().length > 0;
    const hasMeta  = meta && (meta.model || meta.duration_ms);
    if (!hasSteps && !hasText && !hasMeta && !meta?.assignments?.length) return null;

    const el = document.createElement('div');
    el.className = 'chat-thinking-panel';

    let stepsHtml = '';
    if (hasSteps) {
        stepsHtml = thinkingSteps.map((s, idx) => {
            const toolLabel = _TOOL_LABELS[s.tool] || (s.tool ? `🔧 ${escapeHtml(s.tool)}` : '');
            const hint = s.args_hint ? `<div class="ctp-step-row2">${escapeHtml(s.args_hint)}</div>` : '';
            const summary = s.summary ? `✓ ${escapeHtml(s.summary.slice(0, 100))}` : '✓';
            return `<div class="ctp-step ctp-step-done">
                <div class="ctp-step-row1">
                    <span class="ctp-step-seq">${idx + 1}</span>
                    <span class="ctp-step-dot"></span>
                    <span class="ctp-step-label">${toolLabel}</span>
                    <span class="ctp-step-status">${summary}</span>
                </div>${hint}
            </div>`;
        }).join('');
    }

    let textHtml = '';
    if (hasText) {
        textHtml = `<div class="ctp-thinking-text">${escapeHtml(thinkingText)}</div>`;
    }

    // 始终显示 meta 信息（模型、耗时、tokens）
    let metaHtml = '';
    if (hasMeta) {
        const modelShort = (meta.model || '').replace(/^claude-/, '').replace(/^gemini-/, '');
        const dur = meta.duration_ms ? `${(meta.duration_ms / 1000).toFixed(1)}s` : '';
        const tokens = (meta.input_tokens != null || meta.output_tokens != null)
            ? `${meta.input_tokens ?? '—'}→${meta.output_tokens ?? '—'} tokens` : '';
        const parts = [modelShort, dur, tokens].filter(Boolean);
        metaHtml = `<div class="ctp-meta">${parts.map(p => escapeHtml(p)).join(' · ')}</div>`;
    }

    const title = hasSteps
        ? `思考了 ${thinkingSteps.length} 步`
        : hasText ? '推理过程'
        : `${escapeHtml(meta?.agent_type || 'Agent')} LLM 调用`;

    controls.mount(el, `
        <button type="button" class="ctp-header ctp-ticket-header" aria-expanded="false" ${controls.click((_event, node) => node.setAttribute('aria-expanded', String(node.closest('.chat-thinking-panel').classList.toggle('ctp-expanded'))))}>
            <span class="ctp-icon">✦</span>
            <span class="ctp-title">${title}</span>
            <span class="ctp-toggle">∨</span>
        </button>
        <div class="ctp-body">${metaHtml}${textHtml}${stepsHtml}</div>`);
    return el;
}

export {
    _agentDisplayInfo,
    _appendCommentToTicketFeed,
    _applyGroupBoardPlacement,
    _buildTicketAssistantAvatar,
    _buildTicketCommentAsChatMsg,
    _buildTicketCommentEl,
    _buildTicketEventEl,
    _buildTicketThinkingEl,
    _ensureGroupSession,
    _openFeedReplyBox,
    _renderBoardSummary,
    _sendGroupBoardStreaming,
    _syncGroupBoardPlacement,
    _toggleTicketBubble,
    appendToTicketFeed,
    _closeGroupTabMenu as closeGroupTabMenu,
    onNewChatClick,
    openGroupTabMenu,
    startNewGroupChat,
    toggleForceNewTopic,
    toggleGroupMembersPanel,
};
