import { _linkifyTicketIds } from './activity-log.js';
import { api } from './api.js';
import { _chatInputHistory, _restoreChatInputAttachments } from './chat-files.js';
import { abortChatStreaming } from './chat-sessions.js';
import { autoResizeChatInput } from './commands.js';
import { createRenderActions } from './dom/list-controls.js';
import { escHtml, escapeHtml } from './dom/text.js';
import {
    _extEmptyHtml, _extSourceState, _extSumSources, _filterExtData, _injectSearchBox,
    _updateSearchHint,
} from './extension-search.js';
import { showAgentLlmConfigModal } from './model-settings.js';
import { closeJobLogPanel } from './pipeline.js';
import { activityState, chatState, projectState } from './state.js';
import { closeDrawer } from './ticket-artifacts.js';
import { _renderFileBadge, formatTime, initServerHealthCheck } from './workspace-files.js';

// ==================== Agent 配置 ====================

let agentRegistryCache = null;
let _agentDetailRegistry = [];   // [{ group, agent }]  — 供详情面板左栏使用
let _agentDetailActiveName = null;

/** 加载 Agent 列表到设置页 */
async function loadAgentList() {
    const controls = createRenderActions();
    const container = document.getElementById('agentListSettings');
    if (!container) return;

    // 注入 filter 芯片和占位容器（首次）
    const wrapper = container.closest('.settings-card') || container.parentElement;
    let filterBar = wrapper.querySelector('#agentSourceFilter');
    if (!filterBar) {
        filterBar = document.createElement('div');
        filterBar.id = 'agentSourceFilter';
        filterBar.style.cssText = 'display:flex;gap:6px;flex-wrap:wrap;margin-bottom:12px;';
        wrapper.insertBefore(filterBar, container);
    }

    container.innerHTML = '<div style="text-align:center;padding:20px;color:var(--text-muted);font-size:13px;">加载中...</div>';

    try {
        // 先加载内置 agents（保持 agentRegistryCache 供 showAgentDetail 使用）
        const builtinData = await api('/agents');
        agentRegistryCache = builtinData.agents || [];

        // 再加载合并视图（需要 project）
        let allData = null;
        if (projectState.currentProjectId) {
            try {
                allData = await api(`/projects/${projectState.currentProjectId}/agents/all`);
            } catch (e) { /* 无项目时降级 */ }
        }

        if (!allData) {
            // 无项目：只显示内置
            _agentDetailRegistry = agentRegistryCache.map(a => ({ group: '内置', agent: {...a, source: 'builtin'} }));
            container._agentData = { builtin: _agentDetailRegistry.map(entry => entry.agent), user: [], pack: [] };
            _renderAgentView(container, container._agentData, 'all');
            filterBar.innerHTML = '';
            return;
        }

        const counts = allData.counts;
        // 渲染 filter 芯片
        const chips = [
            { key: 'all',     label: '全部', n: counts.total },
            { key: 'builtin', label: '内置', n: counts.builtin },
            { key: 'user',    label: '用户', n: counts.user, hide: counts.user === 0 },
            { key: 'pack',    label: 'Pack', n: counts.pack, hide: counts.pack === 0 },
        ].filter(c => !c.hide);

        controls.mount(filterBar, chips.map(c => `
            <button class="agent-source-chip ${c.key === 'all' ? 'active' : ''}"
                    data-source="${c.key}" data-base-label="${escHtml(c.label)}"
                    ${controls.click(() => switchAgentSourceFilter(c.key))}
                    style="font-size:11px;padding:3px 10px;border-radius:12px;border:1px solid var(--border-color);background:${c.key==='all'?'var(--primary)':'var(--bg-elevated)'};color:${c.key==='all'?'var(--ads-c-fff)':'var(--text-secondary)'};cursor:pointer;">
                ${escHtml(`${c.label} ${c.n || 0}`)}
            </button>`).join(''));

        // 搜索框（Agent 面板走自己的渲染路径，芯片容器 id 也不同，需显式指定锚点）
        _injectSearchBox(wrapper, 'agentListSettings', switchAgentSourceFilter,
                         '搜索 Agent 名称 / 职责 / Action…', '#agentSourceFilter');

        // 缓存 allData 供切换 filter 使用
        container._agentData = allData;
        // 构建详情面板左栏注册表
        _agentDetailRegistry = [];
        for (const ag of (allData.builtin || [])) _agentDetailRegistry.push({ group: '内置', agent: ag });
        for (const ag of (allData.user    || [])) _agentDetailRegistry.push({ group: '用户', agent: ag });
        for (const ag of (allData.pack    || [])) _agentDetailRegistry.push({ group: ag.pack_name || 'Pack', agent: ag });
        _renderAgentView(container, allData, 'all');

    } catch (e) {
        container.innerHTML = '<div style="text-align:center;padding:20px;color:var(--error);">加载失败</div>';
    }
}

function switchAgentSourceFilter(source) {
    _extSourceState['agentListSettings'] = source;
    // 更新芯片高亮
    document.querySelectorAll('.agent-source-chip').forEach(el => {
        const isActive = el.dataset.source === source;
        el.style.background = isActive ? 'var(--primary)' : 'var(--bg-elevated)';
        el.style.color = isActive ? 'var(--ads-c-fff)' : 'var(--text-secondary)';
    });
    const container = document.getElementById('agentListSettings');
    if (container && container._agentData) {
        _renderAgentView(container, container._agentData, source);
    }
}

function _renderAgentView(container, allData, source) {
    const controls = createRenderActions();
    // 关键词过滤（Agent 面板不走 _renderSourceGroups，这里自己接一次）
    _extSourceState['agentListSettings'] = source;
    const _fullTotal = _extSumSources(allData);
    allData = _filterExtData('agentListSettings', allData);
    _updateSearchHint('agentListSettings', _extSumSources(allData), _fullTotal);
    // Agent 面板芯片是 .agent-source-chip，走自己的计数刷新
    document.querySelectorAll('.agent-source-chip').forEach(el => {
        const base = el.dataset.baseLabel;
        if (!base) return;
        const k = el.dataset.source;
        const n = k === 'all' ? (allData.counts?.total || 0) : (allData.counts?.[k] || 0);
        el.textContent = `${base} ${n}`;
        el.style.opacity = n ? '' : '.45';
    });

    const modeLabels = {single: '单步', by_order: '顺序', react: '自主'};
    const modeColors = {single: 'var(--text-muted)', by_order: 'var(--primary)', react: 'var(--success)'};
    const SOURCE_META = {
        builtin: { label: '内置', color: '#6366f1', bg: 'rgba(99,102,241,.12)' },
        user:    { label: '用户', color: '#22c55e', bg: 'rgba(34,197,94,.12)' },
        pack:    { label: 'Pack', color: '#f97316', bg: 'rgba(249,115,22,.12)' },
    };

    function _agentCard(ag) {
        const sm = SOURCE_META[ag.source] || SOURCE_META.builtin;
        const sourceBadge = `<span style="font-size:10px;padding:1px 5px;border-radius:3px;background:${sm.bg};color:${sm.color};margin-left:4px;">${sm.label}${ag.pack_name ? ' · '+escHtml(ag.pack_name) : ''}</span>`;
        const overrideBadge = ag.is_active === false
            ? `<span style="font-size:10px;padding:1px 5px;border-radius:3px;background:rgba(239,68,68,.12);color:var(--ads-c-ef4444);margin-left:4px;">被覆盖</span>`
            : (ag.override_by === null && ag.source !== 'builtin' ? '' : '');
        const actionsHtml = (ag.actions || []).map(a =>
            `<code style="font-size:10px;background:var(--bg);padding:1px 4px;border-radius:3px;color:var(--primary);">${escHtml(typeof a === 'string' ? a : a.name)}</code>`
        ).join(' ') || '';
        const mode = ag.react_mode || '';
        const opacity = ag.is_active === false ? 'opacity:0.45;' : '';

        return `
        <div class="agent-item" ${controls.click(() => showAgentDetail(ag))} style="cursor:pointer;${opacity}">
            <div class="agent-icon">${ag.emoji || ag.icon || '🤖'}</div>
            <div class="agent-info" style="flex:1;min-width:0;">
                <div style="display:flex;align-items:center;flex-wrap:wrap;gap:2px;">
                    <span class="agent-name">${escHtml(ag.name)}</span>
                    ${sourceBadge}${overrideBadge}
                </div>
                <div class="agent-desc" style="font-size:12px;color:var(--text-muted);">${escHtml(ag.description || ag.role || '')}</div>
                ${actionsHtml ? `<div style="margin-top:4px;">${actionsHtml}</div>` : ''}
            </div>
            ${mode ? `<div style="text-align:right;font-size:11px;flex-shrink:0;">
                <span style="color:${modeColors[mode]||'var(--text-muted)'};font-weight:500;">${modeLabels[mode]||mode}</span><br>
                <span style="color:var(--text-muted);">✅${ag.completed_count||0} ❌${ag.error_count||0}</span>
            </div>` : ''}
        </div>`;
    }

    if (source !== 'all') {
        // 平铺过滤视图
        const list = source === 'builtin' ? allData.builtin
                   : source === 'user'    ? allData.user
                   : allData.pack;
        if (!list || list.length === 0) {
            container.innerHTML = _extEmptyHtml('agentListSettings', `暂无 ${SOURCE_META[source]?.label || source} Agent`);
            return;
        }
        controls.mount(container, list.map(_agentCard).join(''));
        return;
    }

    // 全部：分组视图
    let html = '';
    const groups = [
        { key: 'builtin', list: allData.builtin, title: '🏠 内置 Agent',   desc: 'ADS 系统核心 Agent' },
        { key: 'user',    list: allData.user,    title: '👤 用户 Agent',   desc: '来自项目 .claude/agents/ 或 .codebuddy/agents/' },
        { key: 'pack',    list: allData.pack,    title: '📦 Pack Agent',   desc: '已安装的 ConfigPack 提供' },
    ];

    for (const g of groups) {
        if (!g.list || g.list.length === 0) continue;
        // Pack 来源额外按 pack_name 分子组
        let cardsHtml = '';
        if (g.key === 'pack') {
            const byPack = {};
            for (const ag of g.list) {
                const pn = ag.pack_name || '未知';
                if (!byPack[pn]) byPack[pn] = [];
                byPack[pn].push(ag);
            }
            for (const [pn, ags] of Object.entries(byPack)) {
                cardsHtml += `<div style="font-size:11px;color:var(--text-muted);padding:4px 0 2px;font-weight:600;opacity:.7;">📦 ${escHtml(pn)}</div>`;
                cardsHtml += ags.map(_agentCard).join('');
            }
        } else {
            cardsHtml = g.list.map(_agentCard).join('');
        }
        const sm = SOURCE_META[g.key];
        html += `
        <div style="margin-bottom:14px;">
            <div style="display:flex;align-items:center;gap:8px;margin-bottom:6px;padding:6px 8px;background:var(--bg-elevated);border-radius:6px;cursor:pointer;"
                 ${controls.click((_event, node) => node.nextElementSibling.style.display=node.nextElementSibling.style.display==='none'?'':'none')}>
                <span style="font-size:13px;font-weight:600;">${g.title}</span>
                <span style="font-size:11px;padding:1px 6px;border-radius:10px;background:${sm.bg};color:${sm.color};">${g.list.length}</span>
                <span style="font-size:11px;color:var(--text-muted);flex:1;">${g.desc}</span>
                <span style="font-size:11px;color:var(--text-muted);">▾</span>
            </div>
            <div>${cardsHtml}</div>
        </div>`;
    }

    controls.mount(container, html || _extEmptyHtml('agentListSettings', '暂无 Agent'));
}

/** 高亮提示词中的变量占位符 {xxx} */
function highlightPromptVars(text) {
    return escHtml(text).replace(/\{(\w+)\}/g, '<span class="prompt-var">{$1}</span>');
}

/** 显示 Agent 详情弹窗 — 接受 agentName(string) 或 agent 对象 */
function showAgentDetail(agentNameOrObj) {
    let agent;
    if (typeof agentNameOrObj === 'object' && agentNameOrObj !== null) {
        agent = agentNameOrObj;
        // 确保注册表里有该 agent
        if (!_agentDetailRegistry.find(e => e.agent.name === agent.name)) {
            const sm = agent.source || 'builtin';
            const group = sm === 'builtin' ? '内置' : sm === 'user' ? '用户' : (agent.pack_name || 'Pack');
            _agentDetailRegistry.push({ group, agent });
        }
    } else {
        // 先在注册表找，其次降级到 agentRegistryCache
        const entry = _agentDetailRegistry.find(e => e.agent.name === agentNameOrObj);
        if (entry) {
            agent = entry.agent;
        } else if (agentRegistryCache) {
            agent = agentRegistryCache.find(a => a.name === agentNameOrObj);
        }
    }
    if (!agent) return;

    _agentDetailActiveName = agent.name;
    openModal('agentDetailModal');
    _renderAgentDetailList();
    _renderAgentDetailPane(agent);
}

function _renderAgentDetailList() {
    const controls = createRenderActions();
    const listEl = document.getElementById('agentDetailList');
    if (!listEl) return;

    const q = (document.getElementById('agentDetailFilter')?.value || '').trim().toLowerCase();

    const groups = {};
    const groupOrder = [];
    for (const { group, agent } of _agentDetailRegistry) {
        if (q && !agent.name.toLowerCase().includes(q)) continue;
        if (!groups[group]) { groups[group] = []; groupOrder.push(group); }
        groups[group].push(agent);
    }

    if (groupOrder.length === 0) {
        listEl.innerHTML = '<div style="font-size:11px;color:var(--text-muted);padding:8px 6px;">无匹配结果</div>';
        return;
    }

    let html = '';
    for (const g of groupOrder) {
        html += `<div style="font-size:10px;color:var(--text-muted);padding:5px 4px 2px;font-weight:600;opacity:.7;text-transform:uppercase;letter-spacing:.05em;">${escHtml(g)}</div>`;
        for (const ag of groups[g]) {
            const isActive = ag.name === _agentDetailActiveName;
            // 控件持有当前条目，不再按同名 Agent 重找来源。
            html += `<div class="ext-list-item"
                ${controls.click(() => _showAgentDetailByEntry(ag))}
                style="padding:6px 7px;border-radius:4px;cursor:pointer;font-size:12px;margin-bottom:2px;
                       background:${isActive ? 'var(--bg-elevated)' : 'transparent'};
                       border-left:2px solid ${isActive ? 'var(--primary)' : 'transparent'};">
                <span style="margin-right:3px;">${ag.icon || ag.emoji || '🤖'}</span>${escHtml(ag.name)}
            </div>`;
        }
    }
    controls.mount(listEl, html);

    setTimeout(() => {
        const active = listEl.querySelector(`[style*="var(--bg-elevated)"]`);
        if (active) active.scrollIntoView({ block: 'nearest' });
    }, 50);
}

function _showAgentDetailByEntry(agent) {
    _agentDetailActiveName = agent.name;
    _renderAgentDetailList();
    _renderAgentDetailPane(agent);
}

function _renderAgentDetailPane(agent) {
    const controls = createRenderActions();
    const titleEl = document.getElementById('agentDetailTitle');
    const bodyEl  = document.getElementById('agentDetailBody');
    if (!titleEl || !bodyEl) return;

    titleEl.textContent = `${agent.icon || agent.emoji || '🤖'} ${agent.name}`;

    const SOURCE_META_LOCAL = {
        builtin: { label: '内置', color: '#6366f1', bg: 'rgba(99,102,241,.12)' },
        user:    { label: '用户', color: '#22c55e', bg: 'rgba(34,197,94,.12)'  },
        pack:    { label: 'Pack', color: '#f97316', bg: 'rgba(249,115,22,.12)' },
    };
    const sm = SOURCE_META_LOCAL[agent.source] || SOURCE_META_LOCAL.builtin;
    const sourceBadge = `<span style="font-size:10px;padding:2px 7px;border-radius:3px;background:${sm.bg};color:${sm.color};">${sm.label}${agent.pack_name ? ' · '+escHtml(agent.pack_name) : ''}</span>`;

    const modeLabels = { single: '单步执行', by_order: '顺序执行', react: '自主决策(REACT)' };
    const modeColors = { single: 'var(--text-muted)', by_order: 'var(--primary)', react: 'var(--success)' };
    const mode = agent.react_mode || 'single';

    // 描述/role 文本
    const descText = agent.description || agent.role || '';
    // 文件路径：优先用完整 path，降级到 file
    const rawPath = agent.path || agent.file || '';
    const displayFile = rawPath.replace(/\\/g, '/')
        .replace(/^.*?(?=\.claude\/|\.codebuddy\/|backend\/|config_packs\/)/, '')
        || rawPath.replace(/\\/g, '/').split('/').slice(-4).join('/');
    const filePath = _renderFileBadge(rawPath, displayFile, controls);

    let html = `
    <div style="margin-bottom:12px;">
        <div style="font-size:15px;font-weight:600;margin-bottom:4px;">${agent.icon || agent.emoji || '🤖'} ${escHtml(agent.name)}</div>
        ${descText ? `<div style="font-size:12px;color:var(--text-secondary);margin-bottom:6px;">${escHtml(descText)}</div>` : ''}
        <div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center;">${sourceBadge}${filePath}</div>
    </div>
    <hr style="border:none;border-top:1px solid var(--border-color);margin:10px 0;">
    <div style="display:flex;gap:8px;margin-bottom:16px;flex-wrap:wrap;">
        <div class="agent-param-chip">
            <span class="param-label">执行模式</span>
            <span class="param-value" style="color:${modeColors[mode]};font-weight:600;">${modeLabels[mode] || mode}</span>
        </div>
        <div class="agent-param-chip">
            <span class="param-label">状态</span>
            <span class="param-value">${agent.status === 'working' ? '🔄 工作中' : '💤 空闲'}</span>
        </div>
        <div class="agent-param-chip">
            <span class="param-label">完成/异常</span>
            <span class="param-value">✅${agent.completed_count || 0} / ❌${agent.error_count || 0}</span>
        </div>
    </div>
    <div style="margin-bottom:16px;">
        <h4 style="font-size:13px;color:var(--text-muted);margin-bottom:6px;">🧠 模型配置</h4>
        <div style="display:flex;align-items:center;gap:10px;background:var(--bg-elevated);border:1px solid var(--border);border-radius:8px;padding:10px 12px;">
            <span id="agentDetailLlmBadge" style="font-size:12px;color:var(--text-muted);flex:1;">加载中…</span>
            <button class="btn btn-sm" ${controls.click(() => showAgentLlmConfigModal(agent.name))}>⚙️ 配置模型</button>
        </div>
    </div>`;

    // Watch
    if (agent.watch_actions && agent.watch_actions.length > 0) {
        html += `<div style="margin-bottom:16px;">
            <h4 style="font-size:13px;color:var(--text-muted);margin-bottom:6px;">👁 Watch（关注的上游 Action）</h4>
            <div style="display:flex;gap:6px;flex-wrap:wrap;">
                ${agent.watch_actions.map(w => `<code style="font-size:11px;background:var(--bg);padding:2px 6px;border-radius:4px;">${escHtml(w)}</code>`).join('')}
            </div>
        </div>`;
    }

    // Actions
    const actions = agent.actions || [];
    if (actions.length > 0) {
        html += `<h4 style="font-size:13px;color:var(--text-muted);margin-bottom:8px;">⚡ Actions（能力池）</h4>`;
        actions.forEach(a => {
            const schemaMode = a.schema?.mode || 'unknown';
            const schemaType = a.schema?.type || '-';
            const isActionNode = schemaMode === 'ActionNode';
            const isDynamic = schemaMode === 'dynamic';
            const prompt = a.prompt_preview || '';
            const hasPrompt = prompt.length > 0;
            const promptId = 'prompt-' + Math.random().toString(36).slice(2);
            html += `
            <div style="background:var(--bg-elevated);border:1px solid var(--border);border-radius:8px;padding:12px;margin-bottom:8px;">
                <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                    <code style="font-size:13px;font-weight:600;color:var(--primary);">${escHtml(a.name)}</code>
                    ${isActionNode ? '<span style="font-size:10px;background:var(--primary);color:white;padding:1px 5px;border-radius:8px;">ActionNode</span>' : isDynamic ? '' : '<span style="font-size:10px;background:var(--text-muted);color:white;padding:1px 5px;border-radius:8px;">legacy</span>'}
                    ${hasPrompt ? `<span class="prompt-toggle-btn" ${controls.click(() => toggleBlock(promptId))}>📋 查看 Prompt ▾</span>` : ''}
                </div>
                ${a.description ? `<p style="font-size:12px;color:var(--text-muted);margin:4px 0 0;">${escHtml(a.description)}</p>` : ''}
                ${isActionNode ? `<p style="font-size:11px;color:var(--text-muted);margin:2px 0 0;">Schema: <code>${escHtml(schemaType)}</code></p>` : ''}
                ${hasPrompt ? `<pre id="${promptId}" class="agent-prompt-preview" style="display:none;">${escHtml(prompt)}</pre>` : ''}
            </div>`;
        });
    } else {
        html += `<div style="color:var(--text-muted);font-size:12px;padding:8px;">Legacy 模式（无独立 Action）</div>`;
    }

    // 整体提示词
    if (agent.agent_prompt) {
        const apId = 'ap-' + Math.random().toString(36).slice(2);
        html += `
        <div style="margin-top:16px;">
            <h4 style="font-size:13px;color:var(--text-muted);margin-bottom:8px;">
                📝 系统提示词（摘要）
                <span class="prompt-toggle-btn" ${controls.click(() => toggleBlock(apId))} style="margin-left:8px;">展开 ▾</span>
            </h4>
            <pre id="${apId}" class="agent-prompt-preview" style="display:none;">${escHtml(agent.agent_prompt)}</pre>
        </div>`;
    }

    // Markdown 内容（用户/Pack agent 有 content 字段）
    const rawContent = agent.content || '';
    if (rawContent) {
        // 剥离 frontmatter (--- ... ---)
        const bodyText = rawContent.startsWith('---')
            ? rawContent.replace(/^---[\s\S]*?\n---\s*\n?/, '').trim()
            : rawContent.trim();
        if (bodyText) {
            html += `<hr style="border:none;border-top:1px solid var(--border-color);margin:14px 0 10px;">
            <div id="agentDetailMdBody" class="md-preview md-compact"></div>`;
            controls.mount(bodyEl, html);
            const mdEl = document.getElementById('agentDetailMdBody');
            if (window.marked) {
                try { mdEl.innerHTML = marked.parse(bodyText); } catch(e) { mdEl.textContent = bodyText; }
            } else {
                mdEl.textContent = bodyText;
            }
            return;
        }
    }

    controls.mount(bodyEl, html);
    // 异步填模型配置徽标（生效配置摘要 + 继承/自定义状态）
    _fillAgentDetailLlmBadge(agent.name);
}

async function _fillAgentDetailLlmBadge(agentName) {
    const el = document.getElementById('agentDetailLlmBadge');
    if (!el) return;
    try {
        const data = await api('/llm/agents');
        const a = (data.agents || []).find(x => x.agent_type === agentName);
        if (!el.isConnected) return;   // 弹窗已切到别的 agent
        if (!a) { el.textContent = '该 Agent 不在 LLM 路由注册表中'; return; }
        const eff = a.effective || {};
        const model = eff.api_format === 'cli' ? (eff.cli_model || eff.model) : eff.model;
        const state = a.has_override
            ? '<span style="color:var(--primary-light);">已自定义</span>'
            : '继承全局';
        el.innerHTML = `${state} · ${escHtml(eff.api_format || '')} · ${escHtml(model || '未配置')}`;
    } catch {
        if (el.isConnected) el.textContent = '配置加载失败';
    }
}

function updateProjRepoName(cardId) {
    const nameEl  = document.getElementById(`projName_${cardId}`);
    const hintEl  = document.getElementById(`projRepoHint_${cardId}`);
    const pathEl  = document.getElementById('confirmProjDefaultPath');
    if (!nameEl || !hintEl) return;
    const name = nameEl.value.trim();
    // kebab-case repo name
    const repoName = name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
    if (repoName) {
        hintEl.textContent = `GitHub 仓库：AiDS-Projects/${repoName}`;
        hintEl.style.display = '';
    } else {
        hintEl.style.display = 'none';
    }
    // 同步更新默认路径预览
    if (pathEl && name) {
        api('/system/settings/projects_default_dir').then(d => {
            const dir = d.value || 'backend/projects/';
            pathEl.innerHTML = `本地路径：<code>${escapeHtml(dir + '\\' + name)}</code>`;
        }).catch(() => {});
    }
}

function toggleBlock(id) {
    const el = document.getElementById(id);
    if (!el) return;
    const isHidden = el.style.display === 'none';
    el.style.display = isHidden ? 'block' : 'none';
    // 切换按钮文字
    const btn = el.previousElementSibling?.tagName === 'SPAN'
        ? el.previousElementSibling
        : el.closest('div')?.querySelector('.prompt-toggle-btn');
    if (btn) btn.textContent = btn.textContent.replace(isHidden ? '▾' : '▴', isHidden ? '▴' : '▾');
}

/** 展开/折叠产出分类（默认全部折叠），翻转分类头箭头 */
function toggleArtifactGroup(bodyId, headEl) {
    const body = document.getElementById(bodyId);
    if (!body) return;
    const isHidden = body.style.display === 'none';
    body.style.display = isHidden ? 'block' : 'none';
    const arrow = headEl?.querySelector('.artifact-group-arrow');
    if (arrow) arrow.textContent = isHidden ? '▾' : '▸';
}

/** 每次打开时从当前工单的历史版本渲染控件，重复打开仍可操作。 */
function openArtifactHistory(title, render) {
    const titleEl = document.getElementById('artifactHistoryTitle');
    const body = document.getElementById('artifactHistoryBody');
    if (titleEl) titleEl.textContent = `🕘 ${title} · 历史版本`;
    if (body) {
        const controls = createRenderActions();
        controls.mount(body, render(controls));
    }
    openModal('artifactHistoryModal');
}

/** 切换提示词展开/折叠 */
function togglePromptSection(labelEl) {
    const arrow = labelEl.querySelector('.prompt-arrow');
    const codeBlock = labelEl.nextElementSibling;
    if (!codeBlock) return;

    const isExpanded = arrow.classList.toggle('expanded');
    codeBlock.style.display = isExpanded ? '' : 'none';
}

// ==================== 模态框 ====================

function openModal(id) {
    document.getElementById(id).classList.add('active');
}

function closeModal(id) {
    const overlay = document.getElementById(id);
    if (overlay) overlay.classList.remove('active');
    // 关闭时重置最大化状态
    const modal = overlay && overlay.querySelector('.modal');
    if (modal) {
        modal.classList.remove('maximized');
        const btn = modal.querySelector('.btn-maximize');
        if (btn) { btn.title = '最大化'; btn.innerHTML = '&#x2922;'; }
        // 重置过滤框
        const filter = modal.querySelector('input[id$="Filter"]');
        if (filter) filter.value = '';
    }
}

function toggleModalMaximize(modalId) {
    const overlay = document.getElementById(modalId);
    if (!overlay) return;
    const modal = overlay.querySelector('.modal');
    if (!modal) return;
    const isMax = modal.classList.toggle('maximized');
    const btn = modal.querySelector('.btn-maximize');
    if (btn) {
        btn.innerHTML = isMax ? '&#x2921;' : '&#x2922;';
        btn.title = isMax ? '还原大小' : '最大化';
    }
}

// 点击 overlay 不关闭（只通过 ESC 或关闭按钮关闭）
// document.querySelectorAll('.modal-overlay').forEach(overlay => {
//     overlay.addEventListener('click', (e) => {
//         if (e.target === overlay) {
//             overlay.classList.remove('active');
//         }
//     });
// });

// ESC 关闭


// ==================== Toast 通知 ====================

function showToast(message, type = 'info') {
    const container = document.getElementById('toastContainer');
    const icons = { success: '✅', error: '❌', warning: '⚠️', info: 'ℹ️' };
    const toast = document.createElement('div');
    toast.className = `toast ${type}`;
    toast.innerHTML = `<span>${icons[type] || ''}</span><span>${escHtml(message)}</span>`;
    container.appendChild(toast);

    setTimeout(() => {
        toast.style.opacity = '0';
        toast.style.transform = 'translateX(100%)';
        toast.style.transition = 'all 0.3s';
        setTimeout(() => toast.remove(), 300);
    }, 4000);
}

// ==================== 底部日志面板 ====================




const LOG_PANEL_MAX_ENTRIES = 500;

/**
 * 初始化日志面板：拖拽调高 + 双击切换
 */
function initLogPanel() {
    const panel = document.getElementById('logPanel');
    const resize = document.getElementById('logPanelResize');
    const header = document.getElementById('logPanelHeader');
    if (!panel || !resize) return;

    // 从 localStorage 恢复状态
    const savedHeight = localStorage.getItem('logPanelHeight');
    const savedCollapsed = localStorage.getItem('logPanelCollapsed');
    if (savedHeight) {
        const h = Math.max(parseInt(savedHeight, 10) || 220, 120);
        panel.style.setProperty('--log-panel-height', h + 'px');
        panel.style.height = h + 'px';
    }
    if (savedCollapsed === 'true') {
        panel.classList.add('collapsed');
        activityState.logPanelCollapsed = true;
        document.getElementById('logPanelToggle').textContent = '▲';
    }

    // 拖拽调整高度（Docking 模式）
    let startY = 0;
    let startH = 0;
    let dragging = false;

    resize.addEventListener('mousedown', (e) => {
        e.preventDefault();
        dragging = true;
        startY = e.clientY;
        startH = panel.offsetHeight;
        resize.classList.add('dragging');
        document.body.style.cursor = 'ns-resize';
        document.body.style.userSelect = 'none';
    });

    document.addEventListener('mousemove', (e) => {
        if (!dragging) return;
        const wrapper = panel.closest('.content-dock-wrapper');
        const wrapperH = wrapper ? wrapper.offsetHeight : window.innerHeight * 0.8;
        const maxH = wrapperH - 100; // 内容区至少保留 100px
        const diff = startY - e.clientY;
        const newH = Math.min(Math.max(startH + diff, 120), maxH);
        panel.style.height = newH + 'px';
        panel.style.setProperty('--log-panel-height', newH + 'px');
    });

    document.addEventListener('mouseup', () => {
        if (!dragging) return;
        dragging = false;
        resize.classList.remove('dragging');
        document.body.style.cursor = '';
        document.body.style.userSelect = '';
        localStorage.setItem('logPanelHeight', panel.offsetHeight);
    });

    // 双击标题切换展开/收起
    header.addEventListener('dblclick', (e) => {
        if (e.target.tagName === 'SELECT' || e.target.tagName === 'BUTTON') return;
        toggleLogPanel();
    });

    // 初始化服务健康检查
    initServerHealthCheck();
}

/**
 * 切换日志面板展开/收起
 */
function toggleLogPanel() {
    const panel = document.getElementById('logPanel');
    activityState.logPanelCollapsed = !activityState.logPanelCollapsed;
    panel.classList.toggle('collapsed', activityState.logPanelCollapsed);
    document.getElementById('logPanelToggle').textContent = activityState.logPanelCollapsed ? '▲' : '▼';
    localStorage.setItem('logPanelCollapsed', activityState.logPanelCollapsed);

    // 展开时清除新消息计数
    if (!activityState.logPanelCollapsed) {
        activityState.logPanelNewCount = 0;
        const badge = document.getElementById('logPanelBadge');
        badge.style.display = 'none';
        badge.textContent = '0';
    }
}

/**
 * 切换自动滚动
 */
function toggleAutoScroll() {
    activityState.logPanelAutoScroll = !activityState.logPanelAutoScroll;
    const btn = document.getElementById('autoScrollBtn');
    btn.style.opacity = activityState.logPanelAutoScroll ? '1' : '0.4';
    btn.title = activityState.logPanelAutoScroll ? '自动滚动: 开' : '自动滚动: 关';
}

/**
 * 清空日志面板
 */
function clearLogPanel() {
    const entries = document.getElementById('logPanelEntries');
    entries.innerHTML = '<div class="log-panel-empty">日志已清空</div>';
    activityState.logPanelNewCount = 0;
    const badge = document.getElementById('logPanelBadge');
    badge.style.display = 'none';
}

/**
 * 追加一条日志到面板
 */
function appendLogEntry(log) {
    const entries = document.getElementById('logPanelEntries');
    if (!entries) return;

    // 去重：同一条日志不重复显示
    if (log.id && entries.querySelector(`[data-log-id="${CSS.escape(log.id)}"]`)) return;

    // 移除空状态提示
    const empty = entries.querySelector('.log-panel-empty');
    if (empty) empty.remove();

    // 解析 detail 消息
    let message = '';
    let detailParsed = {};
    try {
        detailParsed = JSON.parse(log.detail || '{}');
        message = detailParsed.message || '';
    } catch {
        message = log.detail || '';
    }

    const level = log.level || 'info';
    const agent = log.agent_type || 'System';
    const action = log.action || '';
    const time = formatTime(log.created_at) || new Date().toLocaleTimeString('zh-CN', {hour12: false});
    const isLlmCall = action === 'llm_call';

    // 构建状态变化
    let statusHtml = '';
    if (log.from_status && log.to_status) {
        statusHtml = `<span class="log-entry-status">${getStatusLabel(log.from_status)} <span class="arrow">→</span> ${getStatusLabel(log.to_status)}</span>`;
    }

    // LLM 调用的额外标签（tokens + 耗时）
    let llmBadgesHtml = '';
    if (isLlmCall && detailParsed.duration_ms) {
        const dur = detailParsed.duration_ms;
        const inT = detailParsed.input_tokens || 0;
        const outT = detailParsed.output_tokens || 0;
        llmBadgesHtml = `
            <span class="log-entry-badge llm-dur">${dur >= 1000 ? (dur / 1000).toFixed(1) + 's' : dur + 'ms'}</span>
            <span class="log-entry-badge llm-tokens">${inT}→${outT}</span>
        `;
    }

    const div = document.createElement('div');
    div.className = `log-entry new ${level}${isLlmCall ? ' llm-call' : ''}`;
    if (log.id) div.dataset.logId = log.id;
    const controls = createRenderActions();
    controls.mount(div, `
        <span class="log-entry-time">${escHtml(time)}</span>
        <span class="log-entry-level ${level}">${isLlmCall ? '🤖' : level.toUpperCase()}</span>
        <span class="log-entry-agent">${escHtml(agent)}</span>
        <span class="log-entry-action">${escHtml(isLlmCall ? 'AI调用' : action)}</span>
        ${statusHtml}
        ${llmBadgesHtml}
        <span class="log-entry-msg">${_linkifyTicketIds(controls, message, null)}</span>
    `);

    // 检查筛选条件（与 filterLogPanel 保持一致，包括关键字）
    const levelFilter = (document.getElementById('logLevelFilter')?.value || '').toLowerCase();
    const agentFilter =  document.getElementById('logAgentFilter')?.value || '';
    const kwFilter    = (document.getElementById('logSearchInput')?.value || '').trim().toLowerCase();
    const entryText   = (div.textContent || '').toLowerCase();
    if (levelFilter && levelFilter !== level.toLowerCase()) div.style.display = 'none';
    if (agentFilter && !entryText.includes(agentFilter.toLowerCase())) div.style.display = 'none';
    if (kwFilter    && !entryText.includes(kwFilter)) div.style.display = 'none';

    entries.appendChild(div);

    // 移除超出上限的旧日志
    while (entries.children.length > LOG_PANEL_MAX_ENTRIES) {
        entries.removeChild(entries.firstChild);
    }

    // 自动滚动
    if (activityState.logPanelAutoScroll) {
        const body = document.getElementById('logPanelBody');
        if (body) body.scrollTop = body.scrollHeight;
    }

    // 收起状态时显示新消息计数
    if (activityState.logPanelCollapsed) {
        activityState.logPanelNewCount++;
        const badge = document.getElementById('logPanelBadge');
        badge.textContent = activityState.logPanelNewCount > 99 ? '99+' : activityState.logPanelNewCount;
        badge.style.display = 'inline-block';
    }

    // 1 秒后移除高亮动画 class
    setTimeout(() => div.classList.remove('new'), 1000);
}

/**
 * 日志面板筛选
 */
function filterLogPanel() {
    const levelFilter = (document.getElementById('logLevelFilter')?.value || '').toLowerCase();
    const agentFilter =  document.getElementById('logAgentFilter')?.value || '';
    const rawSearch   = (document.getElementById('logSearchInput')?.value || '').trim();
    const entries     =  document.getElementById('logPanelEntries');
    if (!entries) return;

    // 解析搜索语法：支持 tool:xxx  agent:xxx  error:  普通关键词
    let kw = rawSearch, kwTool = '', kwAgent = '', kwOnlyError = false;
    if (rawSearch) {
        const toolM  = rawSearch.match(/\btool:(\S*)/i);
        const agentM = rawSearch.match(/\bagent:(\S*)/i);
        if (toolM)  { kwTool  = toolM[1].toLowerCase(); kw = kw.replace(toolM[0], '').trim(); }
        if (agentM) { kwAgent = agentM[1].toLowerCase(); kw = kw.replace(agentM[0], '').trim(); }
        if (/\berror:\b/i.test(rawSearch)) { kwOnlyError = true; kw = kw.replace(/error:/gi,'').trim(); }
    }

    const _matches = (el) => {
        // 取文本内容用于关键词匹配
        const text      = (el.textContent || '').toLowerCase();
        const levelText = (el.querySelector('.log-entry-level, .log-action')?.textContent || '').toLowerCase();
        const agentText =  el.querySelector('.log-entry-agent, .log-agent')?.textContent || '';

        // 级别下拉
        if (levelFilter) {
            const elLevel = el.classList.contains('error') || levelText.includes('error') ? 'error'
                          : el.classList.contains('warn')  || levelText.includes('warn')  ? 'warn'
                          : 'info';
            if (elLevel !== levelFilter) return false;
        }
        // Agent 下拉
        if (agentFilter && !agentText.includes(agentFilter)) return false;

        // 搜索框语法
        if (kwOnlyError && !el.classList.contains('error') && !text.includes('error')) return false;
        if (kwTool  && !text.includes(kwTool))  return false;
        if (kwAgent && !agentText.toLowerCase().includes(kwAgent)) return false;
        if (kw      && !text.includes(kw.toLowerCase())) return false;

        return true;
    };

    // 同时过滤两种日志条目类型
    entries.querySelectorAll('.log-entry, .log-item').forEach(el => {
        el.style.display = _matches(el) ? '' : 'none';
    });
}

/**
 * 进入项目后加载历史日志到面板
 */
async function loadLogPanelHistory() {
    if (!projectState.currentProjectId) return;
    try {
        const data = await api(`/projects/${projectState.currentProjectId}/logs?limit=50`);
        const logs = data.logs || [];
        // 历史日志按时间正序显示（API 返回 DESC，翻转一下）
        logs.reverse().forEach(log => appendLogEntry(log));
    } catch (e) {
        console.warn('[LogPanel] 加载历史日志失败:', e);
    }
}

// ==================== 工具函数 ====================


function formatDate(iso) {
    if (!iso) return '-';
    try {
        const d = new Date(iso);
        return `${d.getMonth() + 1}/${d.getDate()}`;
    } catch { return '-'; }
}

function pad(n) { return n.toString().padStart(2, '0'); }

const STATUS_LABELS = {
    // 新 Agent 阶段
    planning_in_progress: '📋 策划中', planning_done: '策划完成',
    ux_design_in_progress: '🎨 UX设计中', ux_design_done: 'UX设计完成',
    art_design_in_progress: '🖼️ 美术设计中', art_design_done: '美术设计完成',
    // 原有阶段
    pending: '待规划', architecture_in_progress: '🏗️ 架构中', architecture_done: '架构完成',
    development_in_progress: '💻 开发中', development_done: '开发完成',
    review_in_progress: '🔍 审查中', review_passed: '审查通过',
    acceptance_passed: '✅ 验收通过', acceptance_rejected: '❌ 验收不通过',
    testing_in_progress: '🧪 测试中', testing_done: '测试通过', testing_failed: '测试不通过',
    h5_typecheck_passed: 'H5 类型检查通过', h5_typecheck_failed: 'H5 类型检查失败',
    h5_playtest_passed: 'H5 试玩通过', h5_playtest_failed: 'H5 试玩失败',
    deploying: '🚀 部署中', deployed: '已部署', cancelled: '已取消',
    blocked: '🚧 已阻塞',
    submitted: '已提交', analyzing: '分析中', decomposed: '已拆单',
    in_progress: '进行中', paused: '⏸️ 已暂停', completed: '已完成',
    director_brief_in_progress: '视频简报中', director_brief_ready: '视频简报待确认',
    director_brief_done: '视频简报完成', director_brief_rejected: '视频简报被打回',
    director_brief_failed: '视频简报失败',
    director_script_in_progress: '讲稿拆解中', director_script_ready: '讲稿待确认',
    director_script_done: '讲稿完成',
    director_visual_in_progress: '视觉声音锁定中', director_visual_ready: '人物音色待确认',
    director_visual_done: '视觉声音已锁定',
    director_prompts_in_progress: '分镜 Prompt 编写中', director_prompts_done: '分镜 Prompt 完成',
    director_clip_trial_in_progress: '片段1 试生成中', director_clip_trial_ready: '片段1 待确认',
    director_clip_trial_done: '片段1 已确认',
    director_batch_gen_in_progress: '批量生成中', director_batch_gen_done: '全部片段已生成',
    director_deliver_in_progress: '成片交付中', director_deliver_done: '素材包已交付',
};

// 细粒度状态 → 7 个展示状态的映射
const DISPLAY_STATUS_MAP = {
    pending:                    'pending',
    todo:                       'todo',
    // 展示状态自映射
    in_progress:                'in_progress',
    in_review:                  'in_review',
    done:                       'done',
    // 进行中：所有 _in_progress + deploying + analyzing
    planning_in_progress:       'in_progress',
    ux_design_in_progress:      'in_progress',
    art_design_in_progress:     'in_progress',
    html_prototype_in_progress: 'in_progress',
    architecture_in_progress:   'in_progress',
    development_in_progress:    'in_progress',
    review_in_progress:         'in_progress',
    testing_in_progress:        'in_progress',
    deploying:                  'in_progress',
    analyzing:                  'in_progress',
    // 验收打回 = 等待返工（orchestrator 会自动派 rework），不是硬停，显示「进行中」
    // 而非「已阻塞」——否则看起来像要人工介入，实际是自动流转
    acceptance_rejected:        'in_progress',
    // 审核中：各阶段 done/passed 等待下一步确认
    planning_done:              'in_review',
    ux_design_done:             'in_review',
    art_design_done:            'in_review',
    html_prototype_done:        'in_review',
    architecture_done:          'in_review',
    development_done:           'in_review',
    acceptance_passed:          'in_review',
    review_passed:              'in_review',
    // 已阻塞：拒绝/失败/卡住
    acceptance_rejected:        'blocked',
    testing_failed:             'blocked',
    html_prototype_failed:      'blocked',
    h5_typecheck_failed:        'blocked',
    h5_typecheck_passed:        'in_review',
    h5_playtest_failed:         'blocked',
    h5_playtest_passed:         'in_review',
    blocked:                    'blocked',
    // 已完成
    testing_done:               'done',
    deployed:                   'done',
    completed:                  'done',
    // 已取消
    cancelled:                  'cancelled',
};

const DISPLAY_STATUS_LABELS = {
    pending:     '待规划',
    todo:        '待办',
    in_progress: '进行中',
    in_review:   '审核中',
    done:        '已完成',
    blocked:     '已阻塞',
    cancelled:   '已取消',
};

/** 把细粒度状态映射到展示状态 */
function toDisplayStatus(status) {
    if (!status) return 'pending';
    if (DISPLAY_STATUS_MAP[status]) return DISPLAY_STATUS_MAP[status];
    // 与后端 _classify_board_column 后缀规则对齐（director_*_ready 等动态状态）
    if (status.endsWith('_in_progress')) return 'in_progress';
    if (status.endsWith('_passed') || status.endsWith('_done') || status.endsWith('_ready')) return 'in_review';
    if (status.endsWith('_failed') || status.endsWith('_rejected')) return 'blocked';
    return 'in_progress';
}

function getStatusLabel(status) {
    return STATUS_LABELS[status] || status || '-';
}

function getArtifactIcon(type) {
    const icons = {
        prd: '📋', architecture: '🏗️', code: '💻', test: '🧪', deploy_config: '🚀', screenshot: '🖼️',
        ux_design: '🎨', art_design: '🖼️', design_tokens: '🎨',
        html_prototype: '🌐', report: '📊',
    };
    return icons[type] || '📦';
}

function tryFormatJson(str) {
    if (!str) return '';
    try {
        return JSON.stringify(JSON.parse(str), null, 2);
    } catch {
        return str;
    }
}


// ==================== 配置 Tab: 执行命令 ====================

async function loadJobCommands() {
    const entries = document.getElementById('jobLogEntries');
    entries.innerHTML = '<div class="log-panel-empty">加载执行命令...</div>';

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
        let commands = [];
        if (ticketId) {
            const data = await api(`/tickets/${ticketId}/commands`);
            commands = data.commands || [];
        } else if (reqId) {
            const data = await api(`/requirements/${reqId}/commands`);
            commands = (data.commands || []).filter(c => {
                if (!stageKey) return true;
                const agentMap = {
                    'requirement_analysis': 'ProductAgent',
                    'architecture': 'ArchitectAgent',
                    'development': 'DevAgent',
                    'testing': 'TestAgent',
                    'deployment': 'DeployAgent',
                };
                return c.agent_type === agentMap[stageKey];
            });
        }

        if (commands.length === 0) {
            entries.innerHTML = '<div class="log-panel-empty">暂无执行命令记录</div>';
            return;
        }

        const cmdTypeIcons = {
            write_file: '📝',
            git_commit: '💾',
            git_push: '🚀',
            agent_invoke: '🤖',
            llm_call: '🧠',
        };

        const cmdTypeLabels = {
            write_file: '写入文件',
            git_commit: 'Git 提交',
            git_push: 'Git 推送',
            agent_invoke: 'Agent 调用',
            llm_call: 'LLM 调用',
        };

        let html = '<div class="cmd-list">';
        let currentAction = '';
        for (const cmd of commands) {
            // 按 action 分组
            const actionLabel = `${cmd.agent_type} → ${cmd.action}`;
            if (actionLabel !== currentAction) {
                if (currentAction) html += '</div>';
                currentAction = actionLabel;
                html += `<div class="cmd-group">
                    <div class="cmd-group-header">
                        <span class="cmd-group-icon">🤖</span>
                        <span class="cmd-group-title">${actionLabel}</span>
                    </div>`;
            }

            const icon = cmdTypeIcons[cmd.command_type] || '⚡';
            const typeLabel = cmdTypeLabels[cmd.command_type] || cmd.command_type;
            const statusClass = cmd.status === 'success' ? 'cmd-success' : 'cmd-fail';
            const duration = cmd.duration_ms ? `(${cmd.duration_ms}ms)` : '';

            html += `<div class="cmd-item ${statusClass}">
                <span class="cmd-step">#${cmd.step_order + 1}</span>
                <span class="cmd-icon">${icon}</span>
                <span class="cmd-type">${typeLabel}</span>
                <span class="cmd-text">${escapeHtml(cmd.command)}</span>
                <span class="cmd-duration">${duration}</span>
                <span class="cmd-status-dot ${statusClass}"></span>
            </div>`;
        }
        if (currentAction) html += '</div>';
        html += '</div>';

        entries.innerHTML = html;
    } catch (err) {
        entries.innerHTML = `<div class="log-panel-empty">加载失败: ${err.message}</div>`;
    }
}

export function initAgents() {
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
            // 正在流式对话时：全局 Esc 中止（不依赖输入框焦点）
            if (chatState.chatSending && chatState.streamAbortController) {
                e.preventDefault();
                const input = document.getElementById('chatInput');
                const prevMsg = _chatInputHistory[0] || '';
                abortChatStreaming();
                chatState.chatSending = false;
                if (input && prevMsg) {
                    input.value = prevMsg;
                    // 中止后重新发送时，那条消息带的图片 / 文档也要还在
                    _restoreChatInputAttachments(0);
                    autoResizeChatInput?.();
                    input.focus();
                }
                showToast('已停止生成', 'info');
                return;
            }
            document.querySelectorAll('.modal-overlay.active').forEach(m => m.classList.remove('active'));
            closeDrawer();
            closeJobLogPanel();
        }
    });
}

export {
    DISPLAY_STATUS_LABELS, LOG_PANEL_MAX_ENTRIES, STATUS_LABELS, _renderAgentDetailList,
    appendLogEntry, clearLogPanel, closeModal, filterLogPanel, formatDate, getArtifactIcon,
    getStatusLabel, initLogPanel, loadAgentList, loadJobCommands, loadLogPanelHistory,
    openArtifactHistory, openModal, pad, showToast, toDisplayStatus, toggleArtifactGroup,
    toggleAutoScroll, toggleBlock, toggleLogPanel, toggleModalMaximize, tryFormatJson,
    updateProjRepoName,
};
