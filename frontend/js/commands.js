import { showToast } from './agents.js';
import { api, originalApi } from './api.js';
import { _chatThinkingFinish, sendChatMessage } from './chat-compose.js';
import { _chatInputHistory, _rememberChatInput, _restoreChatInputAttachments, _snapshotChatAttachments, formatChatContent } from './chat-files.js';
import { _nextCardId, _saveGlobalChatToStorage, removeChatDoc } from './chat-panel.js';
import { abortChatStreaming } from './chat-sessions.js';
import { _openTasksPanel } from './chat-thinking.js';
import { createRenderActions } from './dom/list-controls.js';
import { escHtml, escapeHtml } from './dom/text.js';
import { checkLLMStatus, showAgentLlmConfigModal } from './model-settings.js';
import { chatState, modelSettingsState, projectState } from './state.js';

// ==================== /test 斜杠命令 ====================

const _AGENT_TEST_LIST = [
    { id: 'ChatAssistant', label: '💬 ChatAssistant', desc: '项目内 AI 助手对话' },
    { id: 'ProductAgent',  label: '📋 ProductAgent',  desc: '需求分析 + 拆单' },
    { id: 'ArchitectAgent',label: '🏗 ArchitectAgent', desc: '架构设计文档' },
    { id: 'DevAgent',      label: '👨‍💻 DevAgent',      desc: '代码开发 + 自测' },
    { id: 'ReviewAgent',   label: '🔍 ReviewAgent',    desc: '代码审查' },
    { id: 'TestAgent',     label: '🧪 TestAgent',      desc: '验收测试' },
    { id: 'ImageProcessor',label: '🎨 ImageProcessor', desc: 'LightAI 生图 API' },
];

// ==================== 斜杠命令系统 ====================

        // 从后端加载的命令列表缓存
 // 缓存对应的项目 ID（切换项目时失效）

// @mention Agent 路由配置（与后端 _AGENT_CONFIG 对齐）
const _AGENT_MENTIONS = [
    { name: 'DevAgent',          emoji: '👨‍💻', desc: '代码开发 / 架构设计', color: '#58a6ff' },
    { name: 'TestAgent',         emoji: '🧪',  desc: '测试 / Bug 分析',    color: '#3fb950' },
    { name: 'OrchestratorAgent', emoji: '🎯',  desc: '需求拆分 / 任务规划', color: '#d2a8ff' },
    { name: 'ChatAssistant',     emoji: '🤖',  desc: '通用 AI 助手',       color: '#e6a817' },
];
const _AGENT_MENTION_MAP = {};


/** 将 #chatTyping 气泡替换成 Agent 样式（emoji 头像 + 主题色），并隐藏思考面板 */
function _morphTypingToAgent(agentName) {
    const info = _AGENT_MENTIONS.find(a => a.name === agentName);
    if (!info) return;
    const el = document.getElementById('chatTyping');
    if (!el) return;
    const c = info.color;
    el.innerHTML = `
        <div class="chat-msg-avatar group-agent-avatar"
             style="background:${c}20;border:1.5px solid ${c}40;color:${c};font-size:16px;width:28px;height:28px;border-radius:50%;display:flex;align-items:center;justify-content:center;flex-shrink:0;">
            ${info.emoji}
        </div>
        <div class="chat-msg-content">
            <div style="color:${c};font-size:11px;font-weight:600;margin-bottom:3px;margin-left:2px;">${escapeHtml(info.name)}</div>
            <div class="chat-msg-bubble" style="display:inline-block;width:fit-content;border-left:3px solid ${c}40;">
                <div class="chat-typing">
                    <div class="chat-typing-dot"></div>
                    <div class="chat-typing-dot"></div>
                    <div class="chat-typing-dot"></div>
                </div>
            </div>
        </div>`;
    // 折叠残留的思考面板（@mention 是 REST，无思考事件）
    _chatThinkingFinish();
}

async function _loadSlashCommands() {
    const pid = projectState.currentProjectId || '';
    // 项目切换时清缓存，重新加载（合并项目级 .claude/commands/ + .ads/commands/）
    if (chatState.slashCommands.length > 0 && chatState.slashCommandsProjectId === pid) return chatState.slashCommands;
    try {
        const url = pid ? `/commands?project_id=${encodeURIComponent(pid)}` : '/commands';
        const data = await api(url);
        chatState.slashCommands = data.commands || [];
        chatState.slashCommandsProjectId = pid;
    } catch {}
    return chatState.slashCommands;
}

function _buildModelSelectorChipsHtml(controls, cardId, models, currentModel) {
    if (!models || !models.length) {
        return `<div style="grid-column:1/-1;padding:12px;color:var(--text-muted);text-align:center;">暂无预设模型列表，可在右上角「⚙ 配置」中手动输入或使用 <code>/model &lt;模型名&gt;</code></div>`;
    }
    return models.map(m => {
        const isCur = m === currentModel;
        return `<button type="button" class="model-select-chip${isCur ? ' active' : ''}" data-model="${escapeHtml(m)}" ${controls.click(() => _selectModelFromCard(cardId, m))}>`
            + `<span class="model-chip-dot"></span>`
            + `<span class="model-chip-name" title="${escapeHtml(m)}">${escapeHtml(m)}</span>`
            + `<span class="model-chip-tag">当前</span>`
            + `</button>`;
    }).join('');
}

function _renderModelSelectorCardHtml(controls, cardId, data) {
    const models = Array.isArray(data.models) ? data.models : [];
    const cur = data.current_model || '';
    const isCli = data.api_format === 'cli';
    // agy 留空 = 用 CLI 默认模型；直接显示「未设置」会让人以为缺了配置
    const curLabel = cur || (isCli && data.cli_type === 'agy' ? 'agy 默认模型' : '');
    const modeLabel = isCli ? `CLI · ${data.cli_type || 'claude'}` : `API · ${data.api_format || 'anthropic'}`;
    const syncBtn = (isCli && data.cli_type !== 'custom')
        ? `<button type="button" class="model-card-btn" id="${cardId}_sync" ${controls.click(() => _syncModelSelectorCard(cardId, data.cli_type, data.cli_cmd || ''))}>↻ 同步列表</button>`
        : '';
    const filterHtml = models.length > 6
        ? `<input type="text" class="model-card-filter" placeholder="🔍 搜索过滤模型…" ${controls.bind({input: (_event, node) => _filterModelSelectorCard(cardId, node.value)})}>`
        : '';
    return `
        <div class="chat-model-selector-card" id="${cardId}" data-current-model="${escapeHtml(cur)}">
            <div class="model-card-header">
                <div class="model-card-title">🤖 <span>选择模型</span> <code style="font-size:11px;opacity:.75;">/model</code></div>
                <div class="model-card-actions">
                    ${syncBtn}
                    <button type="button" class="model-card-btn" ${controls.click(() => showAgentLlmConfigModal('ChatAssistant'))}>⚙ 高级配置</button>
                </div>
            </div>
            <div class="model-card-meta">
                <span>当前模型：<span class="model-card-current-badge" id="${cardId}_cur">${escapeHtml(curLabel || '未设置')}</span></span>
                <span>接入方式：<strong>${escapeHtml(modeLabel)}</strong></span>
                <span>可用：<strong id="${cardId}_count">${models.length}</strong> 个</span>
            </div>
            ${filterHtml}
            <div class="model-card-grid" id="${cardId}_list">
                ${_buildModelSelectorChipsHtml(controls, cardId, models, cur)}
            </div>
        </div>`;
}

function _filterModelSelectorCard(cardId, query) {
    const list = document.getElementById(`${cardId}_list`);
    if (!list) return;
    const q = String(query || '').trim().toLowerCase();
    list.querySelectorAll('.model-select-chip').forEach(btn => {
        const name = (btn.dataset.model || '').toLowerCase();
        btn.style.display = (!q || name.includes(q)) ? '' : 'none';
    });
}

async function _selectModelFromCard(cardId, modelName) {
    if (!modelName) return;
    const card = document.getElementById(cardId);
    const curBadge = document.getElementById(`${cardId}_cur`);
    const list = document.getElementById(`${cardId}_list`);
    if (card) card.dataset.currentModel = modelName;
    if (curBadge) curBadge.textContent = modelName;
    if (list) {
        list.querySelectorAll('.model-select-chip').forEach(btn => {
            btn.classList.toggle('active', btn.dataset.model === modelName);
        });
    }
    try {
        const url = projectState.currentProjectId
            ? `/projects/${projectState.currentProjectId}/commands/model`
            : `/commands/model`;
        const resp = await originalApi(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ args: modelName, session_id: projectState.currentChatSessionId }),
        });
        if (!resp.success) {
            throw new Error(resp.output || '切换失败');
        }
        await checkLLMStatus();
        showToast(`模型已切换为 ${modelName}`, 'success');
        if (!projectState.currentProjectId) _saveGlobalChatToStorage();
    } catch (e) {
        showToast(`切换模型失败: ${e.message || e}`, 'error');
    }
}

async function _syncModelSelectorCard(cardId, cliType, cliCmd) {
    const btn = document.getElementById(`${cardId}_sync`);
    const list = document.getElementById(`${cardId}_list`);
    const countEl = document.getElementById(`${cardId}_count`);
    const card = document.getElementById(cardId);
    if (btn) {
        btn.disabled = true;
        btn.textContent = '同步中…';
    }
    try {
        const data = await api('/llm/cli-models/refresh', {
            method: 'POST',
            body: { cli_type: cliType, cli_cmd: cliCmd },
        });
        const models = Array.isArray(data.models) ? data.models : [];
        if (models.length && cliType) {
            modelSettingsState.cliModelOptions[cliType] = models;
        }
        const cur = card?.dataset?.currentModel || document.getElementById(`${cardId}_cur`)?.textContent || '';
        if (list) {
            const controls = createRenderActions();
            controls.mount(list, _buildModelSelectorChipsHtml(controls, cardId, models, cur));
        }
        if (countEl) countEl.textContent = String(models.length);
        const filterInput = card?.querySelector('.model-card-filter');
        if (filterInput && filterInput.value) _filterModelSelectorCard(cardId, filterInput.value);
        showToast(data.message || `已同步 ${models.length} 个模型`, data.ok === false ? 'warning' : 'success');
    } catch (e) {
        showToast(`同步模型列表失败: ${e.message || e}`, 'error');
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.textContent = '↻ 同步列表';
        }
    }
}

async function _handleSlashCommand(input) {
    const controls = createRenderActions();
    const parts = input.slice(1).split(/\s+/);
    const name = parts[0].toLowerCase();
    const args = parts.slice(1).join(' ');

    // /tasks 特殊处理：打开分屏任务面板
    if (name === 'tasks') {
        _openTasksPanel();
        return;
    }

    // 显示执行中提示
    const container = document.getElementById('chatMessages');
    const bubble = document.createElement('div');
    bubble.className = 'chat-msg system-msg';
    bubble.innerHTML = `<div class="cmd-executing">⚡ 执行 <code>/${escapeHtml(name)}</code>${args ? ' ' + escapeHtml(args) : ''}…</div>`;
    container?.appendChild(bubble);
    scrollChatToBottom();

    try {
        const url = projectState.currentProjectId
            ? `/projects/${projectState.currentProjectId}/commands/${name}`
            : `/commands/${name}`;
        const resp = await originalApi(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ args, session_id: projectState.currentChatSessionId }),
        });

        bubble.remove();

        // Skill 触发：把 skill 全文交给 AI 加载并执行（转成一条聊天消息）
        if (resp.success && resp.data && resp.data.type === 'run_skill') {
            const sk = resp.data;
            const task = (sk.args || '').trim();
            const input2 = document.getElementById('chatInput');
            if (input2) {
                input2.value = task
                    ? `请使用 ${sk.skill_name} skill 完成以下任务：${task}`
                    : `请加载并使用 ${sk.skill_name} skill，先向我说明它能做什么。`;
                sendChatMessage();
            }
            return;
        }

        // /model 无参数：弹出可交互的模型选择卡片
        if (resp.success && resp.data && resp.data.type === 'model_selector') {
            const cardId = _nextCardId('model_card');
            const out = document.createElement('div');
            out.className = 'chat-msg system-msg';
            controls.mount(out, _renderModelSelectorCardHtml(controls, cardId, resp.data));
            container?.appendChild(out);
            scrollChatToBottom();
            if (!projectState.currentProjectId) _saveGlobalChatToStorage();
            return;
        }

        if (resp.success && resp.data && resp.data.type === 'model_switched') {
            checkLLMStatus();
        }

        // 渲染结果
        const out = document.createElement('div');
        out.className = 'chat-msg system-msg';
        const icon = resp.success ? '✅' : '❌';
        controls.mount(out, `<div class="cmd-result ${resp.success ? 'cmd-ok' : 'cmd-fail'}">
            <span class="cmd-label">${icon} <code>/${escapeHtml(name)}</code></span>
            <div class="cmd-output">${formatChatContent(controls, resp.output || '')}</div>
        </div>`);
        container?.appendChild(out);
        scrollChatToBottom();

        // 处理 compact_triggered 等特殊事件
        if (resp.sse_events) {
            for (const ev of resp.sse_events) {
                if (ev.type === 'compact_triggered') {
                    // 触发历史压缩（告知用户）
                    showToast('对话历史压缩已触发', 'info');
                } else if (ev.type === 'clear_history') {
                    // 清空当前对话历史
                    chatState.chatHistory = [];
                    const msgs = document.getElementById('chatMessages');
                    if (msgs) msgs.innerHTML = '';
                    showToast('对话历史已清空', 'info');
                }
            }
        }

        // 斜杠命令结果持久化（仅全局模式，项目内走 session 持久化）
        if (!projectState.currentProjectId) _saveGlobalChatToStorage();
    } catch(e) {
        bubble.remove();
        const out = document.createElement('div');
        out.className = 'chat-msg system-msg';
        out.innerHTML = `<div class="cmd-result cmd-fail">❌ <code>/${escapeHtml(name)}</code> 执行失败: ${escapeHtml(String(e))}</div>`;
        container?.appendChild(out);
        scrollChatToBottom();
        if (!projectState.currentProjectId) _saveGlobalChatToStorage();
    }
}

// 输入时显示斜杠命令补全
async function _onChatInputChange(val) {
    // @AgentName 补全（优先于 @file 检测）
    if (val.includes('@') && !val.startsWith('/')) {
        const agentTail = val.match(/@([A-Za-z]*)$/);
        if (agentTail) {
            const query = agentTail[1].toLowerCase();
            const matched = _AGENT_MENTIONS.filter(a => a.name.toLowerCase().startsWith(query));
            if (matched.length > 0) {
                _showAgentMentionSuggestions(matched);
                return;
            }
        }
        // @file 提示
        const atMatch = val.match(/@([A-Za-z]:[/\\][^\s]*|[./~][^\s]*|\/[^\s]*)$/);
        if (atMatch) {
            _showAtFileTip(atMatch[0]);
        } else if (val.endsWith('@')) {
            _showAtFileTip('@');
        } else {
            _hideSlashSuggestions();
        }
        return;
    }
    if (!val.startsWith('/') || val.startsWith('/ ')) {
        _hideSlashSuggestions(); return;
    }
    // 排除 UE 资产路径（/Script/、/Game/ 等：/ 后紧跟大写字母，或含多段 /）
    if (/^\/[A-Z]/.test(val) || (val.match(/\//g) || []).length > 1) {
        _hideSlashSuggestions(); return;
    }
    const query = val.slice(1).toLowerCase();
    if (query.includes(' ')) { _hideSlashSuggestions(); return; }  // 已输入参数，不补全

    const cmds = await _loadSlashCommands();
    const matched = cmds.filter(c => c.name.toLowerCase().startsWith(query)).slice(0, 6);
    if (matched.length === 0) { _hideSlashSuggestions(); return; }
    _showSlashSuggestions(matched);
}

function _showSlashSuggestions(cmds) {
    const controls = createRenderActions();
    let box = document.getElementById('slashSuggestBox');
    if (!box) {
        box = document.createElement('div');
        box.id = 'slashSuggestBox';
        box.className = 'slash-suggest-box';
        const wrap = document.querySelector('.chat-input-wrap');
        wrap?.insertAdjacentElement('afterbegin', box);  // 插入 wrap 內部最前面
    }
    controls.mount(box, cmds.map((c, i) => `
        <div class="slash-suggest-item${i === 0 ? ' slash-suggest-active' : ''}"
             ${controls.click(() => _selectSlashSuggestion('/' + c.name))}>
            <span class="slash-cmd-name">${c.source === 'skill' ? '📚 ' : ''}/${c.name}</span>
            ${c.args_hint ? `<span class="slash-cmd-hint">${escapeHtml(c.args_hint)}</span>` : ''}
            <span class="slash-cmd-desc">${escapeHtml(c.description)}</span>
        </div>`).join(''));
    box.style.display = 'block';
}

function _showAgentMentionSuggestions(agents) {
    const controls = createRenderActions();
    let box = document.getElementById('slashSuggestBox');
    if (!box) {
        box = document.createElement('div');
        box.id = 'slashSuggestBox';
        box.className = 'slash-suggest-box';
        const wrap = document.querySelector('.chat-input-wrap');
        wrap?.insertAdjacentElement('afterbegin', box);
    }
    controls.mount(box, agents.map((a, i) => `
        <div class="slash-suggest-item${i === 0 ? ' slash-suggest-active' : ''}"
             ${controls.click(() => _selectAgentMention(a.name))}>
            <span class="slash-cmd-name">${a.emoji} @${a.name}</span>
            <span class="slash-cmd-desc">${escapeHtml(a.desc)}</span>
        </div>`).join(''));
    box.style.display = 'block';
}

function _selectAgentMention(name) {
    const input = document.getElementById('chatInput');
    if (input) {
        input.value = input.value.replace(/@[A-Za-z]*$/, `@${name} `);
        input.focus();
        autoResizeChatInput();
    }
    _hideSlashSuggestions();
}

// ultrathink：設置最大 thinking budget，顯示視覺提示
async function _activateUltrathink() {
    showToast('⚡ ultrathink 已啟動 — 最大推理預算', 'info');
    try {
        const url = projectState.currentProjectId
            ? `/projects/${projectState.currentProjectId}/commands/think`
            : `/commands/think`;
        await originalApi(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ args: 'on', session_id: projectState.currentChatSessionId,
                                   thinking_budget: 32000 }),
        });
        // 前端標記輸入框，視覺提示進入 ultrathink 模式
        const input = document.getElementById('chatInput');
        if (input) {
            input.style.borderColor = 'rgba(163,113,247,0.8)';
            setTimeout(() => { if (input) input.style.borderColor = ''; }, 3000);
        }
    } catch(e) { /* ignore */ }
}

function _hideSlashSuggestions() {
    const box = document.getElementById('slashSuggestBox');
    if (box) box.style.display = 'none';
}

// @file 提示氣泡
function _showAtFileTip(partial) {
    let box = document.getElementById('atFileTipBox');
    if (!box) {
        box = document.createElement('div');
        box.id = 'atFileTipBox';
        box.className = 'slash-suggest-box';
        const wrap = document.querySelector('.chat-input-wrap');
        wrap?.insertAdjacentElement('afterbegin', box);  // 插入 wrap 內部最前面
    }
    box.innerHTML = `<div class="slash-suggest-item">
        <span class="slash-cmd-name">@file</span>
        <span class="slash-cmd-desc">輸入文件路徑，如 @G:/A_Works/... 或 @./readme.md，文件內容將自動注入</span>
    </div>`;
    box.style.display = 'block';
    setTimeout(() => { if (box) box.style.display = 'none'; }, 3000);
}

function _selectSlashSuggestion(cmd) {
    const input = document.getElementById('chatInput');
    if (input) {
        input.value = cmd + ' ';
        input.focus();
        autoResizeChatInput();
    }
    _hideSlashSuggestions();
}

function _handleSlashTest(cmd) {
    const parts = cmd.split(/\s+/);
    const target = parts[1] || '';  // '' = 展示面板, 'all' = 全测, 'DevAgent' = 单测

    // 找或创建测试面板
    let panelEl = document.getElementById('agentTestPanel');
    if (!panelEl) {
        panelEl = document.createElement('div');
        panelEl.id = 'agentTestPanel';
        panelEl.className = 'agent-test-panel';
        const container = document.getElementById('chatMessages');
        if (container) container.appendChild(panelEl);
    }
    _renderAgentTestPanel(panelEl, {});

    if (target === 'all') {
        _runAgentTests(panelEl, _AGENT_TEST_LIST.map(a => a.id));
    } else if (target) {
        _runAgentTests(panelEl, [target]);
    }
    scrollChatToBottom();
}

function _renderAgentTestPanel(el, results) {
    const controls = createRenderActions();
    const rows = _AGENT_TEST_LIST.map(a => {
        const r = results[a.id];
        let statusHtml = '<span style="color:var(--text-muted)">–</span>';
        if (r) {
            if (r._running) statusHtml = `<span class="at-running">⏳ 测试中</span>`;
            else if (r.passed) statusHtml = `<span class="at-pass">✅ 通过 <small>${r.elapsed_ms}ms</small></span>`;
            else if (r.type === 'timeout') statusHtml = `<span class="at-fail">⏰ 超时</span>`;
            else statusHtml = `<span class="at-fail">❌ ${escHtml((r.error || '失败').slice(0, 50))}</span>`;
        }
        return `<tr>
            <td class="at-agent-name">${a.label}</td>
            <td class="at-desc">${a.desc}</td>
            <td class="at-status">${statusHtml}</td>
            <td><button class="btn btn-xs at-run-btn" ${controls.click(() => _runAgentTests(document.getElementById('agentTestPanel'),a.id))} ${r?._running?'disabled':''}>测试</button></td>
        </tr>`;
    }).join('');

    const ctxNote = projectState.currentProjectId ? '' :
        ' <small style="color:var(--text-muted);font-weight:400;">（自动借用已有项目运行）</small>';
    controls.mount(el, `
    <div class="at-header">
        <span>🧪 Agent 健康检测${ctxNote}</span>
        <div style="display:flex;gap:6px;">
            <button class="btn btn-xs btn-primary" ${controls.click(() => _runAgentTests(document.getElementById('agentTestPanel'),null))}>▶ 全部测试</button>
            <button class="btn btn-xs" ${controls.click(() => _resetAgentTests())}>⟳ 重置</button>
            <button class="btn btn-xs" ${controls.click(() => document.getElementById('agentTestPanel').remove())}>✕</button>
        </div>
    </div>
    <table class="at-table"><tbody>${rows}</tbody></table>
    <div class="at-hint">提示：在聊天框输入 <code>/test</code>、<code>/test all</code>、<code>/test DevAgent</code> 触发</div>`);
}

let _atResults = {};

async function _runAgentTests(el, agents) {
    if (!el) return;
    const targets = agents === null ? _AGENT_TEST_LIST.map(a => a.id)
                  : Array.isArray(agents) ? agents : [agents];
    // 全局模式用 /api/agent-test，项目内用 /api/projects/{id}/agent-test
    const baseUrl = projectState.currentProjectId
        ? `/projects/${projectState.currentProjectId}/agent-test`
        : `/agent-test`;

    for (const id of targets) {
        _atResults[id] = { _running: true };
        _renderAgentTestPanel(el, _atResults);
        scrollChatToBottom();
        try {
            const d = await api(`${baseUrl}/${id}`, { method: 'POST' });
            _atResults[id] = { ...d, _running: false };
        } catch (e) {
            _atResults[id] = { passed: false, error: e.message, elapsed_ms: 0, _running: false };
        }
        _renderAgentTestPanel(el, _atResults);
    }
    scrollChatToBottom();
}

function _resetAgentTests() {
    _atResults = {};
    const el = document.getElementById('agentTestPanel');
    if (el) _renderAgentTestPanel(el, {});
}

function handleChatKeydown(e) {
    // Tab 鍵：補全當前高亮的斜杠命令
    if (e.key === 'Tab') {
        const box = document.getElementById('slashSuggestBox');
        if (box && box.style.display !== 'none') {
            e.preventDefault();
            const active = box.querySelector('.slash-suggest-active');
            if (active) active.click();
            return;
        }
    }

    // 上下鍵：在補全列表間導航
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        const box = document.getElementById('slashSuggestBox');
        if (box && box.style.display !== 'none') {
            e.preventDefault();
            const items = [...box.querySelectorAll('.slash-suggest-item')];
            if (!items.length) return;
            const activeIdx = items.findIndex(i => i.classList.contains('slash-suggest-active'));
            const nextIdx = e.key === 'ArrowDown'
                ? (activeIdx + 1) % items.length
                : (activeIdx - 1 + items.length) % items.length;
            items.forEach(i => i.classList.remove('slash-suggest-active'));
            items[nextIdx].classList.add('slash-suggest-active');
            items[nextIdx].scrollIntoView({ block: 'nearest' });
            return;
        }
    }

    if (e.key === 'Escape') {
        const box = document.getElementById('slashSuggestBox');
        if (box && box.style.display !== 'none') {
            _hideSlashSuggestions();
            return;
        }
        // 正在流式对话时：Esc 中止并恢复输入内容
        if (chatState.chatSending && chatState.streamAbortController) {
            e.preventDefault();
            const input = document.getElementById('chatInput');
            const prevMsg = _chatInputHistory[0] || '';  // 最近发送的消息
            abortChatStreaming();
            chatState.chatSending = false;
            if (input && prevMsg) {
                input.value = prevMsg;
                // 中止后重新发送时，那条消息带的图片 / 文档也要还在
                _restoreChatInputAttachments(0);
                autoResizeChatInput();
                input.focus();
            }
            showToast('已停止生成', 'info');
            return;
        }
    }

    if (e.key === 'Enter' && !e.shiftKey) {
        // Enter 也可確認補全
        const box = document.getElementById('slashSuggestBox');
        if (box && box.style.display !== 'none') {
            const active = box.querySelector('.slash-suggest-active');
            if (active) { e.preventDefault(); active.click(); return; }
        }
        e.preventDefault();
        // 斜杠命令拦截
        const input = document.getElementById('chatInput');
        const val = (input?.value || '').trim();
        if (val.startsWith('/test')) {
            _rememberChatInput(val);
            _handleSlashTest(val);
            if (input) input.value = '';
            return;
        }
        // ultrathink 關鍵字 → 最大 thinking budget（A-2）
        if (/\bultrathink\b/i.test(val)) {
            _activateUltrathink();
        }
        // 通用斜杠命令路由：只匹配 /字母开头的命令（如 /help、/ue-run），
        // 排除 UE 资产路径（/Script/...、/Game/... 等含大写或多段路径的情况）
        if (val.startsWith('/') && val.length > 1 && !val.startsWith('/ ') && /^\/[a-zA-Z][a-zA-Z0-9\-]*(\s|$)/.test(val)) {
            _rememberChatInput(val);
            _handleSlashCommand(val);
            if (input) input.value = '';
            _hideSlashSuggestions();
            return;
        }
        sendChatMessage();
        return;
    }

    const input = document.getElementById('chatInput');
    if (!input) return;

    if (e.key === 'Backspace' && input.selectionStart === 0 && input.selectionEnd === 0 && chatState.chatPendingDocs.length > 0) {
        e.preventDefault();
        removeChatDoc(chatState.chatPendingDocs.length - 1);
        return;
    }

    if (e.key === 'ArrowUp') {
        // 只在光标在第一行且输入框为空或单行时触发（避免干扰多行编辑）
        const val = input.value;
        const cursorAtStart = input.selectionStart === 0;
        const isSingleLine = !val.includes('\n');
        if (!cursorAtStart && !(isSingleLine && val === '')) return;
        if (_chatInputHistory.length === 0) return;

        e.preventDefault();
        if (chatState.chatHistoryIdx === -1) {
            // 首次按上键，保存当前草稿（文字和还没发送的附件）
            chatState.chatInputDraft = val;
            chatState.chatInputDraftAttachments = _snapshotChatAttachments();
        }
        chatState.chatHistoryIdx = Math.min(chatState.chatHistoryIdx + 1, _chatInputHistory.length - 1);
        input.value = _chatInputHistory[chatState.chatHistoryIdx];
        input.selectionStart = input.selectionEnd = input.value.length;
        autoResizeChatInput();
        // 那条消息当时带的图片 / 文档一起捞回待发送区
        _restoreChatInputAttachments(chatState.chatHistoryIdx);
        return;
    }

    if (e.key === 'ArrowDown') {
        if (chatState.chatHistoryIdx === -1) return;
        e.preventDefault();
        chatState.chatHistoryIdx--;
        input.value = chatState.chatHistoryIdx === -1 ? chatState.chatInputDraft : _chatInputHistory[chatState.chatHistoryIdx];
        input.selectionStart = input.selectionEnd = input.value.length;
        autoResizeChatInput();
        _restoreChatInputAttachments(chatState.chatHistoryIdx);
        return;
    }

    // 任意其他键：重置历史游标
    if (chatState.chatHistoryIdx !== -1 && e.key.length === 1) {
        chatState.chatHistoryIdx = -1;
        chatState.chatInputDraft = '';
    }
}

/**
 * 自动调整输入框高度
 */
let _autoResizeTimer = null;
function autoResizeChatInput() {
    // debounce：16ms（一帧）内只执行一次，避免连续按键触发多次强制 layout
    if (_autoResizeTimer) return;
    _autoResizeTimer = requestAnimationFrame(() => {
        _autoResizeTimer = null;
        const textarea = document.getElementById('chatInput');
        if (!textarea) return;
        textarea.style.height = 'auto';
        textarea.style.height = Math.min(textarea.scrollHeight, 120) + 'px';
    });
}

/**
 * 滚动聊天到底部
 * @param {{settle?: boolean}} [opts] settle=true 时在图片/Markdown/全屏布局稳定后再钉一次
 */
function scrollChatToBottom(opts = {}) {
    // chatMessages 才是实际滚动容器（chat-panel-body 是 overflow:hidden）
    const pin = () => {
        const msgs = document.getElementById('chatMessages');
        if (msgs) {
            msgs.scrollTop = msgs.scrollHeight;
            return;
        }
        const body = document.getElementById('chatPanelBody');
        if (body) body.scrollTop = body.scrollHeight;
    };
    pin();
    requestAnimationFrame(() => {
        pin();
        requestAnimationFrame(pin);
    });
    if (opts.settle) {
        setTimeout(pin, 80);
        setTimeout(pin, 280);
    }
}

/** 快照聊天滚动位置（全屏↔工作台切换用） */
function _snapshotChatScroll() {
    const msgs = document.getElementById('chatMessages');
    if (!msgs) return null;
    const max = Math.max(0, msgs.scrollHeight - msgs.clientHeight);
    return { top: msgs.scrollTop, max, ratio: max > 0 ? msgs.scrollTop / max : 0 };
}

/** 还原聊天滚动位置；容器高度变化较大时（全屏→右栏）按比例还原 */
function _restoreChatScroll(snap) {
    if (!snap) return;
    const apply = () => {
        const msgs = document.getElementById('chatMessages');
        if (!msgs) return;
        const max = Math.max(0, msgs.scrollHeight - msgs.clientHeight);
        let y = snap.top || 0;
        if (snap.max > 0 && Math.abs(max - snap.max) > 48) {
            y = Math.round((snap.ratio || 0) * max);
        }
        msgs.scrollTop = Math.max(0, Math.min(max, y));
    };
    apply();
    requestAnimationFrame(() => { apply(); requestAnimationFrame(apply); });
    setTimeout(apply, 120);
    setTimeout(apply, 300);
}

/**
 * 获取状态颜色
 */
function getStatusColor(status) {
    const colors = {
        'pending': 'var(--text-muted)',
        'submitted': 'var(--info)',
        'analyzing': 'var(--warning)',
        'decomposed': 'var(--accent)',
        'in_progress': 'var(--primary-light)',
        'paused': '#e67e22',
        'completed': 'var(--success)',
        'architecture_in_progress': 'var(--info)',
        'architecture_done': 'var(--success)',
        'development_in_progress': 'var(--info)',
        'development_done': 'var(--success)',
        'acceptance_passed': 'var(--success)',
        'acceptance_rejected': 'var(--error)',
        'testing_in_progress': 'var(--info)',
        'testing_done': 'var(--success)',
        'testing_failed': 'var(--error)',
        'deploying': 'var(--info)',
        'deployed': 'var(--success)',
        'cancelled': 'var(--text-muted)',
    };
    return colors[status] || 'var(--text-muted)';
}

export function initCommands() {
    _AGENT_MENTIONS.forEach(a => { _AGENT_MENTION_MAP[a.name.toLowerCase()] = a.name; });
}

export {
    _AGENT_MENTIONS,
    _AGENT_MENTION_MAP,
    _morphTypingToAgent,
    _onChatInputChange,
    _restoreChatScroll,
    _snapshotChatScroll,
    autoResizeChatInput,
    getStatusColor,
    handleChatKeydown,
    scrollChatToBottom,
};
