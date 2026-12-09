import { closeModal, openModal, showToast, toggleModalMaximize } from './agents.js';
import { api, requestRaw } from './api.js';
import { bindSearchField, createRenderActions } from './dom/list-controls.js';
import { escapeHtml } from './dom/text.js';
import { _COMPAT_META, _SOURCE_META, _compatBadge, _manualOnlyBadge, _srcSuffix } from './extensions.js';
import { projectState } from './state.js';
import { _renderFileBadge } from './workspace-files.js';

// ==================== 扩展面板关键词搜索 ====================
// 每个 Tab 各有一个搜索框（不是共用一个）：8 个面板的数据结构、来源芯片、条目
// 量级都不一样，而搜索必须能跟本面板的「来源」芯片求交集（「只看 Pack 来源里带
// ue5 的 skill」）—— 一个跨 Tab 的全局框做不到这层配对。共用的是下面这套实现。
//
// 数据在 loadXxx 时已整份缓存在容器上（container._skillData 等），所以过滤纯在
// 客户端做，不发请求、不改后端接口。

const _extSearchQuery = {};   // containerId -> 关键词
const _extSourceState = {};   // containerId -> 当前来源芯片（搜索时要保持住）
const _extRerenderFn = {};    // containerId -> 重渲染函数名

const _EXT_SOURCE_KEYS = ['builtin', 'project', 'user', 'pack', 'openspec'];
// CLI 目录视图键：这些数组与 source 数组存在重叠，过滤时单独处理、不计入 total
const _EXT_CLI_KEYS = ['claude', 'codebuddy', 'workbuddy', 'cursor'];

// 参与匹配的字段：只搜元数据，不搜文件正文（content / preview）——
// 正文命中会让「这条为什么出现在结果里」变得没法解释。
const _EXT_SEARCH_KEYS = [
    'name', 'display_name', 'id', 'description', 'role',
    'event', 'matcher', 'command', 'globs', 'transport',
    'cli', 'args_hint', 'pack_name', 'plugin_name', 'marketplace', 'file', 'rel_path',
    'compat', 'compat_label', 'foreign_tools',
    'contains', 'tools', 'actions', 'matched_traits', 'targets',
];

function _extHaystack(item) {
    if (!item || typeof item !== 'object') return '';
    const parts = [];
    for (const k of _EXT_SEARCH_KEYS) {
        const v = item[k];
        if (typeof v === 'string') parts.push(v);
        else if (Array.isArray(v)) {
            for (const x of v) {
                if (typeof x === 'string') parts.push(x);
                else if (x && typeof x === 'object' && typeof x.name === 'string') parts.push(x.name);
            }
        }
    }
    return parts.join('  ').toLowerCase();
}

/** 关键词切分：空格分隔，多个词之间是 AND（「ue5 skill」= 同时含两者） */
function _extTokens(query) {
    return String(query || '').toLowerCase().split(/\s+/).filter(Boolean);
}

function _extItemMatches(item, tokens) {
    if (!tokens.length) return true;
    const hay = _extHaystack(item);
    return tokens.every(t => hay.includes(t));
}

/** 按面板当前关键词过滤 {builtin:[],project:[],...,counts:{}}；无关键词时原样返回 */
function _filterExtData(containerId, data) {
    const tokens = _extTokens(_extSearchQuery[containerId]);
    if (!tokens.length || !data) return data;
    const out = { ...data };
    const counts = { ...(data.counts || {}) };
    let total = 0;
    for (const key of _EXT_SOURCE_KEYS) {
        if (!Array.isArray(data[key])) continue;
        out[key] = data[key].filter(it => _extItemMatches(it, tokens));
        counts[key] = out[key].length;
        total += out[key].length;
    }
    // CLI 视图键：过滤但不计入 total（条目已含在 source 数组里）
    for (const key of _EXT_CLI_KEYS) {
        if (!Array.isArray(data[key])) continue;
        out[key] = data[key].filter(it => _extItemMatches(it, tokens));
        counts[key] = out[key].length;
    }
    counts.total = total;
    out.counts = counts;
    return out;
}

function _extSumSources(data) {
    return _EXT_SOURCE_KEYS.reduce((n, k) => n + ((data && data[k] || []).length), 0);
}

/**
 * 给面板注入搜索框。rerenderFn 是该面板已有的 switchXxxSourceFilter 回调 ——
 * 走它重渲染，搜索就自动继承了来源芯片的当前选择，不用另开一条渲染路径。
 */
function _injectSearchBox(wrapper, containerId, rerenderFn, placeholder, anchorSel) {
    _extRerenderFn[containerId] = rerenderFn;
    let box = wrapper.querySelector(`#${containerId}_search`);
    if (box) return box;
    box = document.createElement('div');
    box.id = `${containerId}_search`;
    box.className = 'ext-search-row';
    box.innerHTML = `
        <input type="search" class="log-search-input ext-search-input"
               id="${containerId}_searchInput"
               placeholder="${escapeHtml(placeholder || '搜索名称 / 描述 / 来源…')}"

               title="空格分隔多个关键词（需同时命中）；Esc 清空">
        <span class="ext-search-hint" id="${containerId}_searchHint"></span>`;
    bindSearchField(box.querySelector('input'), value => _onExtSearch(containerId, value));
    // 放在来源芯片之前（芯片可能还没注入，那就退到列表容器之前）
    const anchor = (anchorSel && wrapper.querySelector(anchorSel))
        || wrapper.querySelector(`#${containerId}_filter`)
        || document.getElementById(containerId);
    if (anchor) wrapper.insertBefore(box, anchor);
    return box;
}

function _onExtSearch(containerId, value) {
    _extSearchQuery[containerId] = value;
    const fn = _extRerenderFn[containerId];
    if (typeof fn === 'function') fn(_extSourceState[containerId] || 'all');
}

function _updateSearchHint(containerId, shown, total) {
    const el = document.getElementById(`${containerId}_searchHint`);
    if (!el) return;
    const q = (_extSearchQuery[containerId] || '').trim();
    el.textContent = q ? `匹配 ${shown} / ${total}` : '';
    el.style.color = (q && shown === 0) ? 'var(--warning)' : 'var(--text-muted)';
}

/** 无匹配时的提示（区分「本来就没有」和「被关键词滤空了」） */
function _extEmptyHtml(containerId, fallback) {
    const q = (_extSearchQuery[containerId] || '').trim();
    return q
        ? `<div class="empty-state-sm">没有匹配「${escapeHtml(q)}」的条目</div>`
        : `<div class="empty-state-sm">${fallback}</div>`;
}

const _extChipBaseLabel = {};  // containerId -> { source: '内置' }  （去掉数字的芯片文案）

function _injectSourceFilter(wrapper, containerId, counts, switchFn) {
    const controls = createRenderActions();
    let bar = wrapper.querySelector(`#${containerId}_filter`);
    if (!bar) {
        bar = document.createElement('div');
        bar.id = `${containerId}_filter`;
        bar.style.cssText = 'display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px;';
        const container = document.getElementById(containerId);
        wrapper.insertBefore(bar, container);
    }
    const chips = [
        { key: 'all',       label: '全部',     n: counts.total },
        { key: 'builtin',   label: '内置',     n: counts.builtin },
        { key: 'project',   label: '项目',     n: counts.project,        hide: !counts.project },
        { key: 'user',      label: '用户',     n: counts.user,           hide: !counts.user },
        { key: 'pack',      label: 'Pack',     n: counts.pack,           hide: !counts.pack },
        { key: 'openspec',  label: 'OpenSpec', n: counts.openspec || 0,  hide: !counts.openspec },
        { key: 'plugin',    label: 'Plugin',   n: counts.plugin || 0,    hide: !counts.plugin },
        { key: 'claude',    label: 'claude',    n: counts.claude || 0,   hide: !counts.claude },
        { key: 'codebuddy', label: 'codebuddy', n: counts.codebuddy || 0, hide: !counts.codebuddy },
        { key: 'workbuddy', label: 'workbuddy', n: counts.workbuddy || 0, hide: !counts.workbuddy },
        { key: 'cursor',    label: 'cursor',    n: counts.cursor || 0,    hide: !counts.cursor },
    ].filter(c => !c.hide);
    controls.mount(bar, chips.map(c => `
        <button class="src-filter-chip" data-panel="${containerId}" data-source="${c.key}"
                data-base-label="${escapeHtml(c.label)}"
                ${controls.click(() => switchFn(c.key))}
                style="font-size:11px;padding:3px 10px;border-radius:12px;border:1px solid var(--border-color);cursor:pointer;
                       background:${c.key==='all'?'var(--primary)':'var(--bg-elevated)'};
                       color:${c.key==='all'?'var(--ads-c-fff)':'var(--text-secondary)'};">
            ${escapeHtml(`${c.label} ${c.n || 0}`)}
        </button>`).join(''));
}

/** 搜索后刷新芯片上的数字 —— 芯片写着「Pack 12」却点进去空的，比不显示更误导 */
function _updateSourceChipCounts(containerId, counts) {
    if (!counts) return;
    document.querySelectorAll(`.src-filter-chip[data-panel="${containerId}"]`).forEach(el => {
        const key = el.dataset.source;
        const base = el.dataset.baseLabel || '';
        const n = key === 'all' ? (counts.total || 0) : (counts[key] || 0);
        el.textContent = `${base} ${n}`;
        el.style.opacity = n ? '' : '.45';
    });
}

function _setSourceFilter(containerId, source) {
    document.querySelectorAll(`.src-filter-chip[data-panel="${containerId}"]`).forEach(el => {
        const active = el.dataset.source === source;
        el.style.background = active ? 'var(--primary)' : 'var(--bg-elevated)';
        el.style.color = active ? 'var(--ads-c-fff)' : 'var(--text-secondary)';
    });
}

function _toggleSourceGroup(headerEl) {
    const itemsEl = headerEl.nextElementSibling;
    const chevron = headerEl.querySelector('.src-grp-chevron');
    if (!itemsEl) return;
    const collapsed = itemsEl.style.display === 'none';
    itemsEl.style.display = collapsed ? '' : 'none';
    if (chevron) chevron.style.transform = collapsed ? '' : 'rotate(-90deg)';
}

// 各面板没给某个来源写标题时的兜底。原先漏写会渲染出 "undefined undefined"，
// 加一个来源就得改 5 处调用点才不出错 —— 这里兜住。
const _DEFAULT_GROUP_TITLES = {
    builtin:  { icon: '🏠', title: '内置',     desc: '' },
    project:  { icon: '📁', title: '项目',     desc: '' },
    user:     { icon: '👤', title: '用户',     desc: '' },
    pack:     { icon: '📦', title: 'Pack',     desc: '已安装 ConfigPack 提供' },
    openspec: { icon: '📐', title: 'OpenSpec', desc: '' },
    plugin:   { icon: '🧩', title: 'Plugin',   desc: '各 AgentClient 已启用插件提供（本机级，只读）' },
};

function _renderSourceGroups(container, data, source, renderItem, groupTitles) {
    const controls = createRenderActions();
    // 记住来源选择：搜索框重渲染时要沿用它，不能把用户选的芯片重置成「全部」
    const cid = container.id;
    if (cid) _extSourceState[cid] = source;

    // 关键词过滤在这里统一做 —— MCP / Skills / Commands / Rules / Hooks
    // 五个面板都走这条渲染路径，各自的 _renderXxxView 不需要重复实现搜索
    const fullTotal = _extSumSources(data);
    if (cid) data = _filterExtData(cid, data);
    if (cid) {
        _updateSearchHint(cid, _extSumSources(data), fullTotal);
        _updateSourceChipCounts(cid, data.counts);
    }

    // 每次渲染全量视图时更新条目 registry（供详情列表使用）
    if (source === 'all') _registerExtItems(data, groupTitles);
    // groupTitles: { builtin, user, pack }
    if (source !== 'all') {
        const list = data[source] || [];
        if (list.length === 0) {
            container.innerHTML = _extEmptyHtml(cid, `暂无${_SOURCE_META[source]?.label || source}来源`);
        } else {
            controls.mount(container, list.map(item => renderItem(item, controls)).join(''));
        }
        return;
    }
    let html = '';
    for (const key of ['builtin', 'project', 'user', 'pack', 'openspec', 'plugin']) {
        const list = data[key] || [];
        if (!list.length) continue;
        const sm = _SOURCE_META[key];
        const gt = groupTitles[key] || _DEFAULT_GROUP_TITLES[key] || key;
        let cardsHtml = '';
        // Pack 和 Plugin 都是容器，一个组里常混着好几个来源 —— 按容器名再分一层，
        // 否则几十条平铺看不出哪条是谁带进来的
        const containerField = key === 'pack' ? 'pack_name'
                             : key === 'plugin' ? 'plugin_name' : null;
        if (containerField) {
            const icon = key === 'pack' ? '📦' : '🧩';
            const byContainer = {};
            for (const item of list) {
                const cn = item[containerField] || '未知';
                if (!byContainer[cn]) byContainer[cn] = [];
                byContainer[cn].push(item);
            }
            for (const [cn, items] of Object.entries(byContainer)) {
                cardsHtml += `<div style="font-size:11px;color:var(--text-muted);padding:4px 0 2px;font-weight:600;opacity:.7;">${icon} ${escapeHtml(cn)}</div>`;
                cardsHtml += items.map(item => renderItem(item, controls)).join('');
            }
        } else {
            cardsHtml = list.map(item => renderItem(item, controls)).join('');
        }
        html += `<div style="margin-bottom:14px;">
            <div style="display:flex;align-items:center;gap:8px;margin-bottom:6px;padding:6px 8px;background:var(--bg-elevated);border-radius:6px;cursor:pointer;user-select:none;"
                 ${controls.click((_event, node) => _toggleSourceGroup(node))}>
                <span style="font-size:10px;transition:transform .15s;" class="src-grp-chevron">▾</span>
                <span style="font-size:13px;font-weight:600;">${escapeHtml(gt.icon)} ${escapeHtml(gt.title)}</span>
                <span style="font-size:11px;padding:1px 6px;border-radius:10px;background:${sm.bg};color:${sm.color};">${list.length}</span>
                <span style="font-size:11px;color:var(--text-muted);flex:1;">${escapeHtml(gt.desc)}</span>
            </div>
            <div class="src-grp-items">${cardsHtml}</div>
        </div>`;
    }
    controls.mount(container, html || _extEmptyHtml(cid, '暂无数据'));
}

// ── Skills ────────────────────────────────────────────────────────────────────

async function loadProjectSkills() {
    const controls = createRenderActions();
    const customContainer = document.getElementById('customSkillsList');
    const sysContainer = document.getElementById('skillsListSettings');
    if (!sysContainer) return;
    sysContainer.innerHTML = '<div class="empty-state-sm">加载中...</div>';

    // 无项目时降级到旧接口
    if (!projectState.currentProjectId) {
        try {
            const resp = await requestRaw('/api/skills');
            if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
            const data = await resp.json();
            _renderLegacySkills(data.skills || [], customContainer);
        } catch (e) {
            sysContainer.innerHTML = `<div class="empty-state-sm">加载失败: ${escapeHtml(e.message)}</div>`;
        }
        return;
    }

    try {
        const data = await api(`/projects/${projectState.currentProjectId}/skills/all`);
        const counts = data.counts;
        const wrapper = sysContainer.closest('.settings-card') || sysContainer.parentElement;
        _injectSourceFilter(wrapper, 'skillsListSettings', counts, switchSkillSourceFilter);
        _injectSearchBox(wrapper, 'skillsListSettings', switchSkillSourceFilter, '搜索 Skill 名称 / 描述 / 所属 Pack…');
        sysContainer._skillData = data;
        _renderSkillView(sysContainer, data, 'all');

        // 自定义 Skill 区块（保持原有逻辑）
        if (customContainer) {
            const customSkills = (data.user || []).filter(s => s.source === 'custom');
            controls.mount(customContainer, customSkills.length === 0
                ? '<div class="empty-state-sm" style="margin-bottom:8px;">暂无自定义 Skill</div>'
                : customSkills.map(sk => `
                    <div class="skill-row">
                        <div class="skill-row-info">
                            <span class="skill-row-name">📄 ${escapeHtml(sk.name)}</span>
                            <span class="skill-row-id">${escapeHtml(sk.id || '')}</span>
                        </div>
                        <div class="skill-row-actions">
                            <button class="btn btn-xs btn-danger-ghost" ${controls.click(() => deleteCustomSkill(sk.id||sk.name, sk.name))} title="删除">🗑</button>
                        </div>
                    </div>`).join(''));
        }
    } catch (e) {
        sysContainer.innerHTML = `<div class="empty-state-sm">加载失败: ${escapeHtml(e.message)}</div>`;
    }
}

function switchSkillSourceFilter(source) {
    _setSourceFilter('skillsListSettings', source);
    const container = document.getElementById('skillsListSettings');
    if (container && container._skillData) _renderSkillView(container, container._skillData, source);
}

function _renderSkillView(container, data, source) {
    const renderItem = (sk, controls) => {
        const sm = _SOURCE_META[sk.source] || _SOURCE_META.builtin;
        const srcBadge = `<span style="font-size:10px;padding:1px 5px;border-radius:3px;background:${sm.bg};color:${sm.color};margin-left:4px;">${sm.label}${_srcSuffix(sk)}</span>`;
        const canToggle = sk.source === 'builtin' && !!projectState.currentProjectId;
        const toggleHtml = canToggle ? `
            <label class="toggle-switch">
                <input type="checkbox" ${sk.enabled !== false ? 'checked' : ''} ${controls.change((_event, node) => toggleProjectSkill(sk.id || sk.name, node.checked))}>
                <span class="toggle-slider"></span>
            </label>` : '';
        const opacity = sk.enabled === false ? ' style="opacity:0.5;cursor:pointer;"' : ' style="cursor:pointer;"';
        const clickData = {name:sk.name, description:sk.description||'', source:sk.source, cli:sk.cli||'', pack_name:sk.pack_name||null, plugin_name:sk.plugin_name||null, marketplace:sk.marketplace||'', file:sk.file||sk.id||sk.name, type:'Skill', emoji:'🎓', preview:sk.preview||'', content:sk.content||sk.preview||'', compat:sk.compat||'', compat_label:sk.compat_label||'', compat_reasons:sk.compat_reasons||[], foreign_tools:sk.foreign_tools||[], foreign_clients:sk.foreign_clients||[], manual_only:!!sk.manual_only};
        return `<div class="skill-row"${opacity} ${controls.click(() => showExtensionDetail(clickData))}>
            <div class="skill-row-info" style="flex:1;min-width:0;">
                <div style="display:flex;align-items:center;flex-wrap:wrap;gap:2px;">
                    <span class="skill-row-name">🎓 ${escapeHtml(sk.name)}</span>${srcBadge}${_compatBadge(sk, 'sm')}${_manualOnlyBadge(sk, 'sm')}
                </div>
                ${sk.description ? `<span class="skill-row-desc">${escapeHtml(sk.description)}</span>` : ''}
            </div>
            <div class="skill-row-actions" ${controls.click(event => event.stopPropagation())}>${toggleHtml}</div>
        </div>`;
    };
    _renderSourceGroups(container, data, source, renderItem, {
        builtin:  { icon: '🏠', title: '内置 Skill',    desc: 'ADS 系统内置，可按项目开关' },
        project:  { icon: '📁', title: '项目 Skill',    desc: '项目仓库 .claude/skills/ 或 .codebuddy/skills/' },
        user:     { icon: '👤', title: '用户 Skill',    desc: '系统用户主目录 ~/.claude/skills/ 或 ~/.codebuddy/skills/' },
        pack:     { icon: '📦', title: 'Pack Skill',    desc: '已安装 ConfigPack 提供' },
        openspec: { icon: '📐', title: 'OpenSpec Skill', desc: '由 OpenSpec 工具提供（.codebuddy/skills/openspec-*/）' },
        plugin:   { icon: '🧩', title: 'Plugin Skill',  desc: '各 Client 已启用插件提供（本机级，只读）' },
    });
}

function _renderLegacySkills(skills, customContainer) {
    const controls = createRenderActions();
    const sysContainer = document.getElementById('skillsListSettings');
    if (!sysContainer) return;
    const globalSkills = skills.filter(s => s.source === 'global');
    const customSkills = skills.filter(s => s.source === 'custom');
    if (globalSkills.length === 0) {
        sysContainer.innerHTML = '<div class="empty-state-sm">暂无全局 Skill</div>';
    } else {
        controls.mount(sysContainer, globalSkills.map(sk => {
            const canToggle = !!projectState.currentProjectId;
            const toggleHtml = canToggle ? `<label class="toggle-switch"><input type="checkbox" ${sk.enabled?'checked':''} ${controls.change((_event, node) => toggleProjectSkill(sk.id,node.checked))}><span class="toggle-slider"></span></label>` : '';
            const dimClass = sk.enabled ? '' : ' style="opacity:0.5"';
            return `<div class="skill-row"${dimClass}><div class="skill-row-info"><span class="skill-row-name">🎓 ${escapeHtml(sk.name)}</span>${sk.description?`<span class="skill-row-desc">${escapeHtml(sk.description)}</span>`:''}</div><div class="skill-row-actions">${toggleHtml}</div></div>`;
        }).join(''));
    }
    if (customContainer) {
        controls.mount(customContainer, customSkills.length === 0
            ? '<div class="empty-state-sm">暂无自定义 Skill</div>'
            : customSkills.map(sk => `<div class="skill-row"><div class="skill-row-info"><span class="skill-row-name">📄 ${escapeHtml(sk.name)}</span></div><div class="skill-row-actions"><button class="btn btn-xs btn-danger-ghost" ${controls.click(() => deleteCustomSkill(sk.id,sk.name))} title="删除">🗑</button></div></div>`).join(''));
    }
}

// ── Commands ──────────────────────────────────────────────────────────────────

async function loadProjectCommands() {
    const container = document.getElementById('commandListSettings');
    if (!container) return;
    container.innerHTML = '<div class="empty-state-sm">加载中...</div>';
    if (!projectState.currentProjectId) return;
    try {
        const data = await api(`/projects/${projectState.currentProjectId}/commands/all`);
        const wrapper = container.closest('.settings-card') || container.parentElement;
        _injectSourceFilter(wrapper, 'commandListSettings', data.counts, switchCommandSourceFilter);
        _injectSearchBox(wrapper, 'commandListSettings', switchCommandSourceFilter, '搜索命令名 / 描述 / 所属 Pack…');
        container._cmdData = data;
        _renderCommandView(container, data, 'all');
    } catch (e) {
        container.innerHTML = `<div class="empty-state-sm">加载失败: ${escapeHtml(e.message)}</div>`;
    }
}

function switchCommandSourceFilter(source) {
    _setSourceFilter('commandListSettings', source);
    const container = document.getElementById('commandListSettings');
    if (container && container._cmdData) _renderCommandView(container, container._cmdData, source);
}

function _renderCommandView(container, data, source) {
    const renderItem = (cmd, controls) => {
        const sm = _SOURCE_META[cmd.source] || _SOURCE_META.builtin;
        const srcBadge = `<span style="font-size:10px;padding:1px 5px;border-radius:3px;background:${sm.bg};color:${sm.color};margin-left:4px;">${sm.label}${_srcSuffix(cmd)}</span>`;
        const overrideBadge = cmd.is_active === false
            ? `<span style="font-size:10px;padding:1px 5px;border-radius:3px;background:rgba(239,68,68,.12);color:var(--ads-c-ef4444);margin-left:4px;">被覆盖</span>` : '';
        const opacity = cmd.is_active === false ? ' style="opacity:0.4;cursor:pointer;"' : ' style="cursor:pointer;"';
        const clickData = {name:cmd.name, description:cmd.description||'', source:cmd.source, pack_name:cmd.pack_name||null, plugin_name:cmd.plugin_name||null, marketplace:cmd.marketplace||'', file:(cmd.file||cmd.name+'.md'), type:'Command', emoji:'⚡', preview:cmd.preview||'', content:cmd.content||cmd.preview||''};
        return `<div class="skill-row"${opacity} ${controls.click(() => showExtensionDetail(clickData))}>
            <div class="skill-row-info" style="flex:1;min-width:0;">
                <div style="display:flex;align-items:center;flex-wrap:wrap;gap:2px;">
                    <span class="skill-row-name">⚡ /${escapeHtml(cmd.name)}</span>${srcBadge}${overrideBadge}
                </div>
                ${cmd.description ? `<span class="skill-row-desc">${escapeHtml(cmd.description)}</span>` : ''}
            </div>
        </div>`;
    };
    _renderSourceGroups(container, data, source, renderItem, {
        builtin:  { icon: '🏠', title: '内置 Command',    desc: 'ADS 系统硬编码命令' },
        project:  { icon: '📁', title: '项目 Command',    desc: '项目 .claude/commands/ 或 .codebuddy/commands/ 或 .ads/commands/' },
        user:     { icon: '👤', title: '用户 Command',    desc: '系统用户主目录 ~/.claude/commands/' },
        pack:     { icon: '📦', title: 'Pack Command',    desc: '已安装 ConfigPack 提供（安装后在 .claude/commands/）' },
        openspec: { icon: '📐', title: 'OpenSpec Command', desc: '由 OpenSpec 工具提供（.codebuddy/commands/opsx/）' },
        plugin:   { icon: '🧩', title: 'Plugin Command',  desc: '各 Client 已启用插件提供（本机级，只读）' },
    });
}

// ── Rules ─────────────────────────────────────────────────────────────────────

async function loadProjectRules() {
    const container = document.getElementById('rulesListSettings');
    if (!container) return;
    container.innerHTML = '<div class="empty-state-sm">加载中...</div>';
    if (!projectState.currentProjectId) return;
    try {
        const data = await api(`/projects/${projectState.currentProjectId}/rules/all`);
        const wrapper = container.closest('.settings-card') || container.parentElement;
        _injectSourceFilter(wrapper, 'rulesListSettings', data.counts, switchRuleSourceFilter);
        _injectSearchBox(wrapper, 'rulesListSettings', switchRuleSourceFilter, '搜索规则名 / 描述 / globs…');
        container._ruleData = data;
        _renderRulesView(container, data, 'all');
    } catch (e) {
        container.innerHTML = `<div class="empty-state-sm">加载失败: ${escapeHtml(e.message)}</div>`;
    }
}

function switchRuleSourceFilter(source) {
    _setSourceFilter('rulesListSettings', source);
    const container = document.getElementById('rulesListSettings');
    if (container && container._ruleData) _renderRulesView(container, container._ruleData, source);
}

function _renderRulesView(container, data, source) {
    const renderItem = (rule, controls) => {
        const sm = _SOURCE_META[rule.source] || _SOURCE_META.builtin;
        const srcBadge = `<span style="font-size:10px;padding:1px 5px;border-radius:3px;background:${sm.bg};color:${sm.color};margin-left:4px;">${sm.label}${_srcSuffix(rule)}</span>`;
        const globsBadge = rule.globs ? `<code style="font-size:10px;background:var(--bg);padding:1px 4px;border-radius:3px;color:var(--text-muted);margin-left:4px;">${escapeHtml(rule.globs)}</code>` : '';
        const clickData = {name:rule.name, description:rule.description||'', source:rule.source, pack_name:rule.pack_name||null, plugin_name:rule.plugin_name||null, marketplace:rule.marketplace||'', file:rule.file||'', type:'Rule', emoji:'📋', preview:rule.preview||'', content:rule.content||rule.preview||''};
        return `<div class="skill-row" style="cursor:pointer;" ${controls.click(() => showExtensionDetail(clickData))}>
            <div class="skill-row-info" style="flex:1;min-width:0;">
                <div style="display:flex;align-items:center;flex-wrap:wrap;gap:2px;">
                    <span class="skill-row-name">📋 ${escapeHtml(rule.name)}</span>${srcBadge}${globsBadge}
                </div>
                ${rule.description ? `<span class="skill-row-desc">${escapeHtml(rule.description)}</span>` : ''}
            </div>
        </div>`;
    };
    _renderSourceGroups(container, data, source, renderItem, {
        builtin: { icon: '🏠', title: '内置 Rule',  desc: 'ADS 系统规则（backend/skills/rules/）' },
        project: { icon: '📁', title: '项目 Rule',  desc: '项目仓库 .claude/rules/ 或 CLAUDE.md' },
        user:    { icon: '👤', title: '用户 Rule',  desc: '系统用户主目录 ~/.claude/rules/' },
        pack:    { icon: '📦', title: 'Pack Rule',  desc: '已安装 ConfigPack 提供' },
        plugin:  { icon: '🧩', title: 'Plugin Rule', desc: '各 Client 已启用插件的 rules/（本机级，只读）' },
    });
}


// ── Hooks ──────────────────────────────────────────────────────────────────────

async function loadProjectHooks() {
    const container = document.getElementById('hooksListSettings');
    if (!container) return;
    container.innerHTML = '<div class="empty-state-sm">加载中...</div>';
    if (!projectState.currentProjectId) return;
    try {
        const data = await api(`/projects/${projectState.currentProjectId}/hooks/all`);
        const wrapper = container.closest('.settings-card') || container.parentElement;
        _injectSourceFilter(wrapper, 'hooksListSettings', data.counts, switchHookSourceFilter);
        _injectSearchBox(wrapper, 'hooksListSettings', switchHookSourceFilter, '搜索事件 / matcher / 命令…');
        container._hookData = data;
        _renderHooksView(container, data, 'all');
    } catch (e) {
        container.innerHTML = `<div class="empty-state-sm">加载失败: ${escapeHtml(e.message)}</div>`;
    }
}

function switchHookSourceFilter(source) {
    _setSourceFilter('hooksListSettings', source);
    const container = document.getElementById('hooksListSettings');
    if (container && container._hookData) _renderHooksView(container, container._hookData, source);
}

function _renderHooksView(container, data, source) {
    const EVENT_COLOR = {
        PreToolUse:       '#f97316',
        PostToolUse:      '#22c55e',
        ToolError:        '#ef4444',
        SessionStart:     '#6366f1',
        SessionEnd:       '#8b5cf6',
        Stop:             '#8b5cf6',
        UserPromptSubmit: '#0ea5e9',
        AssistantStop:    '#0ea5e9',
    };
    const renderItem = (h, controls) => {
        const sm = _SOURCE_META[h.source] || _SOURCE_META.builtin;
        const srcBadge = `<span style="font-size:10px;padding:1px 5px;border-radius:3px;background:${sm.bg};color:${sm.color};margin-left:4px;">${sm.label}${_srcSuffix(h)}</span>`;
        const evtColor = EVENT_COLOR[h.event] || 'var(--text-muted)';
        const evtBadge = `<span style="font-size:10px;padding:1px 6px;border-radius:3px;background:${evtColor}22;color:${evtColor};font-weight:600;">${escapeHtml(h.event)}</span>`;
        const matcherBadge = h.matcher ? `<code style="font-size:10px;background:var(--bg);padding:1px 4px;border-radius:3px;color:var(--text-muted);margin-left:4px;">${escapeHtml(h.matcher)}</code>` : '';
        const filePath = h.rel_path || h.file || '';
        const displayFile = filePath.replace(/\\/g, '/');
        const fileBadge = displayFile ? _renderFileBadge(h.file || '', displayFile, controls) : '';
        const clickData = {
            name: h.name, description: h.command || '', source: h.source,
            pack_name: h.pack_name || null, plugin_name: h.plugin_name || null,
            marketplace: h.marketplace || '', plugin_root: h.plugin_root || '',
            file: h.file || '',
            rel_path: h.rel_path || '',
            type: 'Hook', emoji: '🪝',
            preview: h.command || '', content: h.content || h.command || '',
        };
        return `<div class="skill-row" style="cursor:pointer;" ${controls.click(() => showExtensionDetail(clickData))}>
            <div class="skill-row-info" style="flex:1;min-width:0;">
                <div style="display:flex;align-items:center;flex-wrap:wrap;gap:4px;margin-bottom:2px;">
                    ${evtBadge}${matcherBadge}${srcBadge}
                </div>
                <div style="font-size:11px;color:var(--text-secondary);font-family:monospace;word-break:break-all;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%;">${escapeHtml((h.command || '').slice(0, 120))}</div>
                ${displayFile ? `<div style="margin-top:2px;">${fileBadge}</div>` : ''}
            </div>
        </div>`;
    };
    _renderSourceGroups(container, data, source, renderItem, {
        builtin: { icon: '🏠', title: '内置 Hook',  desc: '系统用户目录 ~/.claude/settings.json 中的 hooks' },
        project: { icon: '📁', title: '项目 Hook',  desc: '项目 .claude/.codebuddy/settings.json 中的 hooks' },
        pack:    { icon: '📦', title: 'Pack Hook',  desc: '已安装 ConfigPack 提供的 hooks' },
        plugin:  { icon: '🧩', title: 'Plugin Hook', desc: '各 Client 已启用插件的 hooks/（命令里的 ${..PLUGIN_ROOT} 由宿主 Client 注入）' },
    });
}



// 注册当前面板的条目列表，供 showExtensionDetail 左侧列表使用
// 每次 _renderSourceGroups 渲染时调用
let _extDetailRegistry = [];  // [{ group, item }]
let _extDetailActiveIdx = 0;

function _registerExtItems(data, groupTitles) {
    _extDetailRegistry = [];
    // 分组顺序必须和 _renderSourceGroups 一致 —— 详情弹窗左侧列表靠下标定位，
    // 顺序对不上会点开错的条目
    for (const key of ['builtin', 'project', 'user', 'pack', 'openspec', 'plugin']) {
        const list = data[key] || [];
        if (!list.length) continue;
        const gt = groupTitles[key] || _DEFAULT_GROUP_TITLES[key] || { title: key, icon: '' };
        const containerField = key === 'pack' ? 'pack_name'
                             : key === 'plugin' ? 'plugin_name' : null;
        if (containerField) {
            const byContainer = {};
            for (const item of list) {
                const cn = item[containerField] || '未知';
                if (!byContainer[cn]) byContainer[cn] = [];
                byContainer[cn].push(item);
            }
            for (const [cn, items] of Object.entries(byContainer)) {
                const groupLabel = `${gt.icon} ${gt.title} · ${cn}`;
                for (const item of items) _extDetailRegistry.push({ group: groupLabel, item });
            }
        } else {
            const groupLabel = `${gt.icon} ${gt.title}`;
            for (const item of list) _extDetailRegistry.push({ group: groupLabel, item });
        }
    }
}

function _toggleExtGroup(headerEl) {
    const modal = document.getElementById('extensionDetailModal');
    if (!modal._collapsedGroups) modal._collapsedGroups = new Set();
    const grpKey = headerEl.dataset.grp;
    const itemsEl = headerEl.nextElementSibling;
    const chevron = headerEl.querySelector('.ext-grp-chevron');
    if (!itemsEl) return;
    const collapsed = modal._collapsedGroups.has(grpKey);
    if (collapsed) {
        modal._collapsedGroups.delete(grpKey);
        itemsEl.style.display = '';
        if (chevron) chevron.style.transform = '';
    } else {
        modal._collapsedGroups.add(grpKey);
        itemsEl.style.display = 'none';
        if (chevron) chevron.style.transform = 'rotate(-90deg)';
    }
}

function showExtensionDetail(itemOrIdx) {
    const controls = createRenderActions();
    const isIdx = typeof itemOrIdx === 'number';
    let item, activeIdx;

    if (isIdx) {
        const entry = _extDetailRegistry[itemOrIdx];
        if (!entry) return;
        item = entry.item;
        activeIdx = itemOrIdx;
    } else {
        item = itemOrIdx;
        // 在 registry 中找到匹配项
        activeIdx = _extDetailRegistry.findIndex(e => e.item.name === item.name && e.item.source === item.source);
    }

    // 创建或复用 modal
    let modal = document.getElementById('extensionDetailModal');
    if (!modal) {
        modal = document.createElement('div');
        modal.id = 'extensionDetailModal';
        modal.className = 'modal-overlay';
        controls.mount(modal, `
            <div class="modal" style="max-width:920px;width:92vw;max-height:86vh;display:flex;flex-direction:column;">
                <div class="modal-header">
                    <h3 id="extDetailTitle" style="margin:0;font-size:15px;">详情</h3>
                    <div style="display:flex;gap:4px;align-items:center;">
                        <button class="btn-icon btn-maximize" title="最大化" ${controls.click(() => toggleModalMaximize('extensionDetailModal'))} style="font-size:14px;">&#x2922;</button>
                        <button class="btn-icon" ${controls.click(() => closeModal('extensionDetailModal'))}>&times;</button>
                    </div>
                </div>
                <div style="display:flex;flex:1;min-height:0;">
                    <div style="width:220px;flex-shrink:0;display:flex;flex-direction:column;border-right:1px solid var(--border-color);">
                        <div style="padding:5px 6px;flex-shrink:0;border-bottom:1px solid var(--border-color);">
                            <input id="extDetailFilter" type="text" placeholder="过滤..." ${controls.bind({input: _renderExtDetailList})} style="width:100%;box-sizing:border-box;font-size:12px;padding:4px 7px;border:1px solid var(--border-color);border-radius:4px;background:var(--bg-elevated);color:var(--text-primary);outline:none;">
                        </div>
                        <div id="extDetailList" style="flex:1;overflow-y:auto;padding:6px;"></div>
                    </div>
                    <div id="extDetailPane" style="flex:1;overflow-y:auto;padding:14px 18px;"></div>
                </div>
            </div>`);
        modal.addEventListener('click', e => { if (e.target === modal) closeModal('extensionDetailModal'); });
        document.body.appendChild(modal);
    }

    openModal('extensionDetailModal');

    // 渲染左侧列表
    _extDetailActiveIdx = activeIdx;
    _renderExtDetailList();
    // 渲染右侧内容
    _renderExtDetailPane(item, activeIdx);
}

function _renderExtDetailList() {
    const controls = createRenderActions();
    const listEl = document.getElementById('extDetailList');
    if (!listEl) return;

    const activeIdx = _extDetailActiveIdx;
    const filterEl = document.getElementById('extDetailFilter');
    const q = filterEl ? filterEl.value.trim().toLowerCase() : '';
    // 搜索时自动展开所有分组
    const modal = document.getElementById('extensionDetailModal');
    if (q && modal && modal._collapsedGroups) modal._collapsedGroups = new Set();

    if (_extDetailRegistry.length === 0) {
        listEl.innerHTML = '';
        return;
    }

    // 按 group 分组，同时应用过滤
    const groups = {};
    const groupOrder = [];
    for (let i = 0; i < _extDetailRegistry.length; i++) {
        const { group, item } = _extDetailRegistry[i];
        if (q && !item.name.toLowerCase().includes(q)) continue;
        if (!groups[group]) { groups[group] = []; groupOrder.push(group); }
        groups[group].push({ item, idx: i });
    }

    if (groupOrder.length === 0) {
        listEl.innerHTML = '<div style="font-size:11px;color:var(--text-muted);padding:8px 6px;">无匹配结果</div>';
        return;
    }

    let html = '';
    for (const g of groupOrder) {
        const gKey = g; // 用 group 标签作 key
        const isCollapsed = modal && modal._collapsedGroups && modal._collapsedGroups.has(gKey);
        const chevronStyle = isCollapsed ? 'transform:rotate(-90deg);' : '';
        html += `<div class="ext-grp-header" data-grp="${escapeHtml(gKey)}" ${controls.click((_event, node) => _toggleExtGroup(node))}
            style="font-size:10px;color:var(--text-muted);padding:5px 4px 2px;font-weight:600;opacity:.8;text-transform:uppercase;letter-spacing:.05em;cursor:pointer;user-select:none;display:flex;align-items:center;gap:3px;">
            <span class="ext-grp-chevron" style="font-size:9px;transition:transform .15s;${chevronStyle}">▾</span>${escapeHtml(g)}</div>`;
        html += `<div class="ext-grp-items"${isCollapsed ? ' style="display:none;"' : ''}>`;
        for (const { item, idx } of groups[g]) {
            const isActive = idx === activeIdx;
            const em = item.emoji || '';
            html += `<div class="ext-list-item" data-idx="${idx}"
                ${controls.click(() => showExtensionDetail(idx))}
                style="padding:6px 7px;border-radius:4px;cursor:pointer;font-size:12px;margin-bottom:2px;
                       background:${isActive ? 'var(--bg-elevated)' : 'transparent'};
                       border-left:2px solid ${isActive ? 'var(--primary)' : 'transparent'};">
                ${em ? `<span style="margin-right:3px;">${escapeHtml(em)}</span>` : ''}${escapeHtml(item.name)}
            </div>`;
        }
        html += `</div>`;
    }
    controls.mount(listEl, html);

    // 滚动到选中项
    setTimeout(() => {
        const active = listEl.querySelector(`[data-idx="${activeIdx}"]`);
        if (active) active.scrollIntoView({ block: 'nearest' });
    }, 50);
}

function _renderExtDetailPane(item, activeIdx) {
    const controls = createRenderActions();
    document.getElementById('extDetailTitle').textContent = `${item.emoji || '📄'} ${item.name}`;

    const sm = _SOURCE_META[item.source] || _SOURCE_META.builtin;
    const srcBadge = `<span style="font-size:11px;padding:2px 7px;border-radius:3px;background:${sm.bg};color:${sm.color};">${sm.label}${_srcSuffix(item)}</span>`;
    const typeBadge = item.type ? `<span style="font-size:11px;padding:2px 7px;border-radius:3px;background:var(--bg-elevated);color:var(--text-muted);">${escapeHtml(item.type)}</span>` : '';

    const rawFile = item.file || '';
    const displayFile = (item.rel_path || '')
        || rawFile.replace(/\\/g, '/').replace(/^.*?(?=backend\/|config_packs\/|\.claude\/|\.codebuddy\/)/, '')
        || rawFile.replace(/\\/g, '/').split('/').slice(-3).join('/');
    const filePath = _renderFileBadge(rawFile, displayFile, controls);

    const rawContent = item.content || item.preview || '';
    const bodyText = rawContent.replace(/^---[\s\S]*?---\r?\n?/, '').trim();

    // 兼容性说明：只有判定出结论且有具体理由时才展开，portable 无理由则只留徽章
    const cm = _COMPAT_META[item.compat];
    const reasons = item.compat_reasons || [];
    const cliBadge = item.cli
        ? `<span style="font-size:11px;padding:2px 7px;border-radius:3px;background:${(_SOURCE_META[item.cli]||{}).bg||'var(--bg-elevated)'};color:${(_SOURCE_META[item.cli]||{}).color||'var(--text-muted)'};">${escapeHtml(item.cli)}</span>`
        : '';
    let compatBlock = '';
    if (cm && reasons.length) {
        const tools = (item.foreign_tools || []);
        compatBlock = `
        <div style="margin:10px 0;padding:9px 11px;border-radius:6px;background:${cm.bg};border-left:3px solid ${cm.color};">
            <div style="font-size:12px;font-weight:600;color:${cm.color};margin-bottom:5px;">
                ${cm.icon} ${escapeHtml(cm.label)} — ${escapeHtml(cm.hint)}
            </div>
            <ul style="margin:0;padding-left:17px;font-size:11.5px;color:var(--text-secondary);line-height:1.65;">
                ${reasons.map(r => `<li>${escapeHtml(r)}</li>`).join('')}
            </ul>
            ${tools.length ? `<div style="margin-top:6px;font-size:11px;color:var(--text-muted);">
                外部工具：${tools.map(t => `<code style="font-size:10.5px;">${escapeHtml(t)}</code>`).join('、')}
            </div>` : ''}
        </div>`;
    } else if (cm) {
        compatBlock = `
        <div style="margin:10px 0;padding:7px 11px;border-radius:6px;background:${cm.bg};border-left:3px solid ${cm.color};
                    font-size:12px;color:${cm.color};">
            ${cm.icon} ${escapeHtml(cm.label)} — ${escapeHtml(cm.hint)}
        </div>`;
    }
    if (item.manual_only) {
        compatBlock += `
        <div style="margin:10px 0;padding:7px 11px;border-radius:6px;background:rgba(100,116,139,.1);
                    border-left:3px solid var(--ads-c-94a3b8);font-size:12px;color:var(--text-secondary);">
            👆 仅显式调用 — 声明了 <code style="font-size:10.5px;">disable-model-invocation</code>，
            AI 不会主动加载，只有你在消息里明确点名时才会用到
        </div>`;
    }

    const pane = document.getElementById('extDetailPane');
    controls.mount(pane, `
        <div style="margin-bottom:12px;">
            <div style="font-size:15px;font-weight:600;margin-bottom:4px;">${item.emoji ? escapeHtml(item.emoji)+' ' : ''}${escapeHtml(item.name)}</div>
            ${item.description ? `<div style="font-size:12px;color:var(--text-secondary);margin-bottom:6px;">${escapeHtml(item.description)}</div>` : ''}
            <div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center;">${srcBadge}${cliBadge}${typeBadge}${filePath}</div>
            ${compatBlock}
        </div>
        <hr style="border:none;border-top:1px solid var(--border-color);margin:10px 0;">
        <div id="extDetailContent" class="md-preview md-compact"></div>`);

    const contentEl = document.getElementById('extDetailContent');
    if (!bodyText) {
        contentEl.innerHTML = '<div class="empty-state-sm">暂无内容</div>';
        return;
    }
    const ext = (item.file || '').split('.').pop().toLowerCase();
    const CODE_EXTS = { py:'python', js:'javascript', ts:'typescript', sh:'bash', json:'json', cpp:'cpp', cs:'csharp', gd:'gdscript', rs:'rust', go:'go', yaml:'yaml', yml:'yaml', toml:'toml' };
    const codeLang = CODE_EXTS[ext];
    if (codeLang) {
        const pre = document.createElement('pre');
        const code = document.createElement('code');
        code.className = `language-${codeLang} hljs`;
        code.textContent = rawContent;
        pre.style.cssText = 'margin:0;border-radius:6px;border:1px solid var(--border-color);overflow-x:auto;';
        pre.appendChild(code);
        contentEl.appendChild(pre);
        if (window.hljs) hljs.highlightElement(code);
    } else if (window.marked) {
        try { contentEl.innerHTML = marked.parse(bodyText); }
        catch (e) { contentEl.textContent = bodyText; }
    } else {
        contentEl.textContent = bodyText;
    }
}


async function toggleProjectSkill(skillId, enabled) {
    if (!projectState.currentProjectId) return;
    const action = enabled ? 'enable' : 'disable';
    try {
        const resp = await requestRaw(`/api/projects/${projectState.currentProjectId}/skills/${skillId}/${action}`, { method: 'POST' });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    } catch (e) {
        showToast(`操作失败: ${e.message}`, 'error');
        loadProjectSkills();
    }
}

async function resetProjectSkill(skillId) {
    if (!projectState.currentProjectId) return;
    try {
        await requestRaw(`/api/projects/${projectState.currentProjectId}/skills/${skillId}`, { method: 'DELETE' });
        loadProjectSkills();
    } catch (e) {
        showToast(`重置失败: ${e.message}`, 'error');
    }
}

async function uploadCustomSkill(input) {
    if (!projectState.currentProjectId) { showToast('请先进入项目', 'warning'); return; }
    const file = input.files[0];
    if (!file) return;
    input.value = '';

    const formData = new FormData();
    formData.append('file', file);
    try {
        const resp = await requestRaw(`/api/projects/${projectState.currentProjectId}/skills/upload`, {
            method: 'POST', body: formData,
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        showToast(`Skill「${data.name}」上传成功`, 'success');
        loadProjectSkills();
    } catch (e) {
        showToast(`上传失败: ${e.message}`, 'error');
    }
}

async function deleteCustomSkill(skillId, name) {
    if (!projectState.currentProjectId) return;
    if (!confirm(`确认删除自定义 Skill「${name}」？`)) return;
    try {
        const resp = await requestRaw(`/api/projects/${projectState.currentProjectId}/skills/custom/${skillId}`, { method: 'DELETE' });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        showToast('已删除', 'success');
        loadProjectSkills();
    } catch (e) {
        showToast(`删除失败: ${e.message}`, 'error');
    }
}

// ── OpenSpec ───────────────────────────────────────────────────────────────────

async function loadOpenSpecDashboard() {
    const el = document.getElementById('openspecDashboardContent');
    if (!el || !projectState.currentProjectId) return;
    try {
        const d = await api(`/projects/${projectState.currentProjectId}/openspec/project-stats`);
        if (!d.total) { el.innerHTML = '<span style="opacity:.5;">暂无工单数据</span>'; return; }
        const { total, openspec: os, superpowers: sp, harness: h } = d;
        const bar = (pct, color) =>
            `<div style="height:6px;background:var(--border);border-radius:3px;overflow:hidden;">
                <div style="height:100%;width:${pct}%;background:${color};border-radius:3px;transition:width .4s;"></div>
            </div>`;
        el.innerHTML = `
        <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:10px;">
            <div style="padding:8px 10px;background:rgba(168,85,247,.08);border:1px solid rgba(168,85,247,.2);border-radius:6px;">
                <div style="font-weight:600;color:var(--ads-c-a855f7);margin-bottom:5px;">📐 规范层</div>
                ${bar(os.coverage_pct, '#a855f7')}
                <div style="margin-top:5px;opacity:.8;">
                    覆盖 <b>${os.coverage_pct}%</b>（${os.proposed + os.verified + os.archived}/${total}）<br>
                    <span style="font-size:10px;">验证 ${os.verified} · 归档 ${os.archived}</span>
                </div>
            </div>
            <div style="padding:8px 10px;background:rgba(245,158,11,.08);border:1px solid rgba(245,158,11,.2);border-radius:6px;">
                <div style="font-weight:600;color:var(--ads-c-f59e0b);margin-bottom:5px;">⚡ 纪律层</div>
                ${bar(sp.coverage_pct, '#f59e0b')}
                <div style="margin-top:5px;opacity:.8;">
                    激活 <b>${sp.coverage_pct}%</b>（${sp.activated}/${total}）<br>
                    <span style="font-size:10px;">TDD · 调试 · 验证铁律</span>
                </div>
            </div>
            <div style="padding:8px 10px;background:rgba(59,130,246,.08);border:1px solid rgba(59,130,246,.2);border-radius:6px;">
                <div style="font-weight:600;color:var(--ads-c-3b82f6);margin-bottom:5px;">🔧 编排层</div>
                ${bar(h.done_pct, '#3b82f6')}
                <div style="margin-top:5px;opacity:.8;">
                    完成 <b>${h.done_pct}%</b>（${h.done}/${total}）<br>
                    <span style="font-size:10px;">变更过 ${h.changed} 个工单</span>
                </div>
            </div>
        </div>
        <div style="margin-top:6px;font-size:10px;opacity:.45;text-align:right;">共 ${total} 个活跃工单</div>`;
    } catch { el.innerHTML = '<span style="opacity:.4;">加载失败</span>'; }
}

async function loadOpenSpecStatus() {
    if (!projectState.currentProjectId) return;
    try {
        const data = await api(`/projects/${projectState.currentProjectId}/openspec/status`);
        _renderOpenSpecStatus(data);
    } catch (e) {
        const bar = document.getElementById('openspecStatusBar');
        if (bar) bar.innerHTML = `<span style="color:var(--danger);">加载状态失败: ${escapeHtml(e.message)}</span>`;
    }
}

function _renderOpenSpecStatus(data) {
    const bar = document.getElementById('openspecStatusBar');
    const initHint = document.getElementById('openspecInitHint');
    const installedCard = document.getElementById('openspecInstalledCard');

    if (bar) {
        const chips = [];
        if (!data.npm_available) {
            chips.push(`<span style="color:var(--danger);">⚠️ npm 未找到</span>`);
        }
        if (data.installed_en) {
            chips.push(`<span style="color:var(--success);">✓ openspec (英文版) 已安装</span>`);
        } else {
            chips.push(`<span style="color:var(--text-muted);">○ openspec (英文版) 未安装</span>`);
        }
        if (data.installed_cn) {
            chips.push(`<span style="color:var(--success);">✓ openspec-cn (中文版) 已安装</span>`);
        } else {
            chips.push(`<span style="color:var(--text-muted);">○ openspec-cn (中文版) 未安装</span>`);
        }
        if (data.initialized) {
            chips.push(`<span style="color:var(--success);">✓ 项目已初始化</span>`);
        } else {
            chips.push(`<span style="color:var(--text-muted);">○ 项目未初始化</span>`);
        }
        bar.innerHTML = chips.join('<span style="color:var(--border);">|</span>');
    }

    if (initHint) {
        initHint.textContent = data.initialized ? '（检测到 openspec/ 目录，可重复初始化更新配置）' : '';
    }

    if (installedCard) {
        installedCard.style.display = data.initialized ? '' : 'none';
        if (data.initialized) {
            _openspecInstalledCache = {
                rules: data.installed_rules || [],
                skills: data.installed_skills || [],
            };
            _injectOpenSpecSearchBox();
            _renderOpenSpecInstalled();
        }
    }
}

// OpenSpec Tab 里唯一「可检索」的是已安装的 Rules / Skills 名单（其余是安装按钮
// 和控制台，没有条目可搜）。所以框只放在那张卡上，不给整个 Tab 加。
let _openspecInstalledCache = null;

function _injectOpenSpecSearchBox() {
    const card = document.getElementById('openspecInstalledCard');
    const content = document.getElementById('openspecInstalledContent');
    if (!card || !content || card.querySelector('#openspecSearchRow')) return;
    const row = document.createElement('div');
    row.id = 'openspecSearchRow';
    row.className = 'ext-search-row';
    row.innerHTML = `
        <input type="search" class="log-search-input ext-search-input" id="openspecSearchInput"
               placeholder="搜索已安装的 Rule / Skill 名称…"

               title="空格分隔多个关键词（需同时命中）；Esc 清空">
        <span class="ext-search-hint" id="openspecSearchHint"></span>`;
    bindSearchField(row.querySelector('input'), _onOpenSpecSearch);
    card.insertBefore(row, content);
}

function _onOpenSpecSearch(value) {
    _extSearchQuery['openspecInstalled'] = value;
    _renderOpenSpecInstalled();
}

function _renderOpenSpecInstalled() {
    const content = document.getElementById('openspecInstalledContent');
    if (!content || !_openspecInstalledCache) return;

    const tokens = _extTokens(_extSearchQuery['openspecInstalled']);
    const q = (_extSearchQuery['openspecInstalled'] || '').trim();
    const hit = (s) => tokens.every(t => String(s).toLowerCase().includes(t));
    const allRules = _openspecInstalledCache.rules;
    const allSkills = _openspecInstalledCache.skills;
    const rules = allRules.filter(hit);
    const skills = allSkills.filter(hit);

    const hintEl = document.getElementById('openspecSearchHint');
    if (hintEl) {
        const shown = rules.length + skills.length;
        const total = allRules.length + allSkills.length;
        hintEl.textContent = q ? `匹配 ${shown} / ${total}` : '';
        hintEl.style.color = (q && shown === 0) ? 'var(--warning)' : 'var(--text-muted)';
    }

    const chip = (s) => `<code style="font-size:11px;padding:1px 6px;border-radius:3px;background:var(--bg-tertiary);">${escapeHtml(s)}</code>`;
    const parts = [];
    if (rules.length) {
        parts.push(`<div style="margin-bottom:8px;"><span style="font-size:12px;font-weight:500;color:var(--text-secondary);">📋 Rules (${rules.length})</span><div style="margin-top:4px;display:flex;flex-wrap:wrap;gap:4px;">${rules.map(chip).join('')}</div></div>`);
    }
    if (skills.length) {
        parts.push(`<div><span style="font-size:12px;font-weight:500;color:var(--text-secondary);">⚡ Skills (${skills.length})</span><div style="margin-top:4px;display:flex;flex-wrap:wrap;gap:4px;">${skills.map(chip).join('')}</div></div>`);
    }
    if (!parts.length) {
        parts.push(q
            ? `<div style="font-size:12px;color:var(--text-muted);">没有匹配「${escapeHtml(q)}」的 Rule / Skill。</div>`
            : `<div style="font-size:12px;color:var(--text-muted);">openspec/ 目录已存在，Rules 与 Skills 将在各面板中以「来源：OpenSpec」标注显示。</div>`);
    }
    content.innerHTML = parts.join('');
}

let _openspecRunning = false;

async function runOpenSpecCmd(command) {
    if (!projectState.currentProjectId) { showToast('请先选择项目', 'error'); return; }
    if (_openspecRunning) { showToast('已有命令运行中，请稍候', 'warning'); return; }

    const consoleCard = document.getElementById('openspecConsoleCard');
    const consoleEl = document.getElementById('openspecConsole');
    if (consoleCard) consoleCard.style.display = '';
    if (consoleEl) consoleEl.textContent = '';

    const LABEL = {
        install_en: '安装（英文版）',
        install_cn: '安装（中文版）',
        init_en: '初始化（英文版）',
        init_cn: '初始化（中文版）',
    };

    _openspecRunning = true;
    _appendOpenSpecLine(`> ${LABEL[command] || command}\n`);

    // 禁用按钮
    ['openspecInstallEnBtn','openspecInstallCnBtn','openspecInitEnBtn','openspecInitCnBtn'].forEach(id => {
        const btn = document.getElementById(id);
        if (btn) btn.disabled = true;
    });

    try {
        const resp = await requestRaw(`/api/projects/${projectState.currentProjectId}/openspec/run`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ command }),
        });

        if (!resp.ok) {
            const err = await resp.text();
            _appendOpenSpecLine(`错误: ${err}\n`);
            return;
        }

        const reader = resp.body.getReader();
        const decoder = new TextDecoder();
        let buf = '';

        while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            buf += decoder.decode(value, { stream: true });

            // 解析 SSE 事件
            const parts = buf.split('\n\n');
            buf = parts.pop();
            for (const part of parts) {
                const lines = part.split('\n');
                let event = 'message', dataStr = '';
                for (const l of lines) {
                    if (l.startsWith('event: ')) event = l.slice(7).trim();
                    if (l.startsWith('data: ')) dataStr = l.slice(6);
                }
                if (!dataStr) continue;
                try {
                    const d = JSON.parse(dataStr);
                    if (event === 'start') {
                        _appendOpenSpecLine(`$ ${d.cmd}\n`);
                    } else if (event === 'line') {
                        _appendOpenSpecLine(d.text + '\n');
                    } else if (event === 'done') {
                        const icon = d.success ? '✓' : '✗';
                        _appendOpenSpecLine(`\n${icon} 退出码: ${d.exit_code}\n`);
                        if (d.success) {
                            showToast(`${LABEL[command]} 成功`, 'success');
                            loadOpenSpecStatus();
                        } else {
                            showToast(`${LABEL[command]} 失败（退出码 ${d.exit_code}）`, 'error');
                        }
                    } else if (event === 'error') {
                        _appendOpenSpecLine(`错误: ${d.message}\n`);
                        showToast(`执行错误: ${d.message}`, 'error');
                    }
                } catch (_) {}
            }
        }
    } catch (e) {
        _appendOpenSpecLine(`请求失败: ${e.message}\n`);
        showToast(`请求失败: ${e.message}`, 'error');
    } finally {
        _openspecRunning = false;
        ['openspecInstallEnBtn','openspecInstallCnBtn','openspecInitEnBtn','openspecInitCnBtn'].forEach(id => {
            const btn = document.getElementById(id);
            if (btn) btn.disabled = false;
        });
    }
}

function _appendOpenSpecLine(text) {
    const el = document.getElementById('openspecConsole');
    if (!el) return;
    el.textContent += text;
    el.scrollTop = el.scrollHeight;
}

function clearOpenSpecConsole() {
    const el = document.getElementById('openspecConsole');
    if (el) el.textContent = '';
    const card = document.getElementById('openspecConsoleCard');
    if (card) card.style.display = 'none';
}

export {
    _extEmptyHtml,
    _extItemMatches,
    _extSearchQuery,
    _extSourceState,
    _extSumSources,
    _extTokens,
    _filterExtData,
    _injectSearchBox,
    _injectSourceFilter,
    _renderSourceGroups,
    _setSourceFilter,
    _toggleSourceGroup,
    _updateSearchHint,
    clearOpenSpecConsole,
    loadOpenSpecDashboard,
    loadOpenSpecStatus,
    loadProjectCommands,
    loadProjectHooks,
    loadProjectRules,
    loadProjectSkills,
    runOpenSpecCmd,
    showExtensionDetail,
    uploadCustomSkill,
};
