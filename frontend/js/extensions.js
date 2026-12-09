import { API } from '../app.js';
import { closeModal, openModal, showToast, toggleModalMaximize } from './agents.js';
import { api, requestRaw } from './api.js';
import { bindSearchField, createRenderActions } from './dom/list-controls.js';
import { escapeHtml } from './dom/text.js';
import {
    _extItemMatches, _extSearchQuery, _extTokens, _injectSearchBox, _injectSourceFilter,
    _renderSourceGroups, _setSourceFilter, _toggleSourceGroup, showExtensionDetail,
} from './extension-search.js';
import { _switchInnerTab } from './navigation.js';
import { extensionsState, projectState } from './state.js';
import { _applyPendingPackHighlight } from './ticket-drawer.js';
import { openPathInExplorer } from './workspace-files.js';

// ==================== 套件与插件 ====================



function switchBundleTab(inner) {
    extensionsState.bundleTab = inner;
    _switchInnerTab('tab-bundles', 'bundle-panel-', inner);
    if (inner === 'packs') {
        _restorePackScope();
        loadProjectPacks();
    }
    if (inner === 'ads') loadAdsPluginList();
    if (inner === 'plugins') loadPluginList();
}

// 内容类型 → 图标。和 _SOURCE_META 里的 Plugin 徽章配套
const _PLUGIN_CONTENT_ICONS = {
    skills: '🎓', commands: '⚡', agents: '🤖',
    rules: '📋', hooks: '🪝', mcp: '🔌', fragments: '🧾',
    actions: '⚙️',
};

async function loadAdsPluginList() {
    const container = document.getElementById('adsPluginList');
    if (!container) return;
    container.innerHTML = '<div class="empty-state-sm">加载中...</div>';
    try {
        const qs = projectState.currentProjectId ? `?project_id=${encodeURIComponent(projectState.currentProjectId)}` : '';
        const resp = await requestRaw(`${API}/plugins/ads${qs}`);
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const data = await resp.json();
        container._adsPluginData = data;
        _renderAdsPluginList(container, data);
    } catch (e) {
        container.innerHTML = `<div class="empty-state-sm">加载失败: ${escapeHtml(e.message)}</div>`;
    }
}

function _renderAdsPluginList(container, data) {
    const controls = createRenderActions();
    const c = data.counts || {};
    const summary = document.getElementById('adsPluginListSummary');
    if (summary) {
        const projectHint = data.project_id
            ? `当前项目会启用 <strong style="color:var(--ads-c-22c55e);">${c.active || 0}</strong> / ${c.shown || 0}`
            : `已加载 <strong style="color:var(--text-primary);">${c.shown || 0}</strong> 个（打开项目后按 traits 标启用）`;
        summary.innerHTML = `
            <div style="display:flex;gap:14px;flex-wrap:wrap;font-size:11px;color:var(--text-muted);
                        padding:8px 10px;background:var(--bg-elevated);border-radius:6px;">
                <span>${projectHint}</span>
            </div>`;
    }
    const tabCount = document.getElementById('bundleCountAds');
    if (tabCount) tabCount.textContent = c.shown ? ` ${c.shown}` : '';

    const plugins = data.plugins || [];
    if (!plugins.length) {
        container.innerHTML = '<div class="empty-state-sm">未发现 ADS 套件（backend/plugins/*/plugin.json）</div>';
        return;
    }

    controls.mount(container, plugins.map(p => {
        const st = p.active === true
            ? { label: '✅ 当前项目会启用', color: '#22c55e', bg: 'rgba(34,197,94,.12)',
                hint: '项目 traits 命中了 required_traits' }
            : p.active === false
            ? { label: '○ 当前项目不会启用', color: 'var(--text-muted)', bg: 'var(--bg-elevated)',
                hint: '换带对应 trait 的项目才会用到这套 Action' }
            : { label: '已加载', color: '#38bdf8', bg: 'rgba(56,189,248,.12)',
                hint: '进程内已注册；打开项目后按 traits 判断是否启用' };

        const chips = Object.entries(p.counts || {})
            .filter(([, n]) => n)
            .map(([k, n]) => `<code class="mcp-tool-tag" style="font-size:10px;">${_PLUGIN_CONTENT_ICONS[k] || '📄'} ${escapeHtml(k)} ${n}</code>`)
            .join('');
        const traits = p.required_traits || {};
        const traitBits = ['any_of', 'all_of', 'none_of']
            .flatMap(k => (traits[k] || []).map(t => `${k === 'none_of' ? '!' : ''}${t}`));
        const traitHtml = traitBits.length
            ? `<span class="skill-row-desc">${traitBits.map(t => `<code class="mcp-tool-tag" style="font-size:10px;">${escapeHtml(t)}</code>`).join(' ')}</span>`
            : '';
        const ver = p.version ? `<span class="skill-row-id">v${escapeHtml(p.version)}</span>` : '';
        const arg = { id: p.id };
        return `
        <div class="skill-row pack-row-clickable" style="cursor:pointer;"
             ${controls.click(() => showAdsPluginDetail(arg))} title="点击查看 Action / skill">
            <div class="skill-row-info">
                <div style="display:flex;align-items:center;flex-wrap:wrap;gap:4px;">
                    <span class="skill-row-name">⚙️ ${escapeHtml(p.name || p.id)}</span>
                    <span style="font-size:10px;padding:1px 6px;border-radius:3px;background:${st.bg};color:${st.color};"
                          title="${escapeHtml(st.hint)}">${st.label}</span>
                    ${chips}
                </div>
                <span class="skill-row-id">${escapeHtml(p.id)} ${ver}</span>
                ${p.description ? `<span class="skill-row-desc">${escapeHtml(p.description)}</span>` : ''}
                ${traitHtml}
            </div>
        </div>`;
    }).join(''));
}

async function showAdsPluginDetail({ id }) {
    const controls = createRenderActions();
    let modal = document.getElementById('adsPluginDetailModal');
    if (!modal) {
        modal = document.createElement('div');
        modal.id = 'adsPluginDetailModal';
        modal.className = 'modal-overlay';
        controls.mount(modal, `
            <div class="modal" style="max-width:760px;width:90vw;max-height:84vh;display:flex;flex-direction:column;">
                <div class="modal-header">
                    <h3 id="adsPluginDetailTitle" style="margin:0;font-size:15px;">ADS 套件</h3>
                    <button class="btn-icon" ${controls.click(() => closeModal('adsPluginDetailModal'))}>&times;</button>
                </div>
                <div id="adsPluginDetailBody" style="flex:1;overflow-y:auto;padding:14px 18px;"></div>
            </div>`);
        modal.addEventListener('click', e => { if (e.target === modal) closeModal('adsPluginDetailModal'); });
        document.body.appendChild(modal);
    }
    const body = document.getElementById('adsPluginDetailBody');
    document.getElementById('adsPluginDetailTitle').textContent = '⚙️ ' + id;
    body.innerHTML = '<div class="empty-state-sm">加载中...</div>';
    openModal('adsPluginDetailModal');
    try {
        const qs = new URLSearchParams({ id, ...(projectState.currentProjectId ? { project_id: projectState.currentProjectId } : {}) });
        const resp = await requestRaw(`${API}/plugins/ads/detail?${qs}`);
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const d = await resp.json();
        document.getElementById('adsPluginDetailTitle').textContent = `⚙️ ${d.name || d.id}`;
        body.innerHTML = _renderAdsPluginDetailBody(d);
    } catch (e) {
        body.innerHTML = `<div class="empty-state-sm">加载失败: ${escapeHtml(e.message)}</div>`;
    }
}

function _renderAdsPluginDetailBody(d) {
    const status = d.active === true ? '当前项目会启用'
        : d.active === false ? '当前项目不会启用' : '已加载（未选项目）';
    const meta = [
        ['标识', d.id],
        ['版本', d.version || '—'],
        ['状态', status],
        ['目录', d.path],
    ].map(([k, v]) => `
        <div style="display:flex;gap:8px;font-size:11px;padding:3px 0;">
            <span style="color:var(--text-muted);min-width:72px;">${escapeHtml(k)}</span>
            <code style="word-break:break-all;">${escapeHtml(String(v || '—'))}</code>
        </div>`).join('');

    const traits = d.required_traits || {};
    const traitRows = ['any_of', 'all_of', 'none_of']
        .filter(k => (traits[k] || []).length)
        .map(k => `<div style="font-size:11px;padding:2px 0 2px 8px;">
            ${escapeHtml(k)} ${(traits[k] || []).map(t => `<code class="mcp-tool-tag" style="font-size:10px;">${escapeHtml(t)}</code>`).join(' ')}
        </div>`).join('');

    const actions = d.actions || [];
    const actionHtml = actions.length ? `
        <div style="margin-top:12px;">
            <div style="font-size:12px;font-weight:600;margin-bottom:4px;">
                ⚙️ actions <span style="font-size:11px;color:var(--text-muted);font-weight:400;">${actions.length}</span>
            </div>
            ${actions.map(a => `<div style="font-size:11px;padding:2px 0 2px 8px;">
                <code>${escapeHtml(a.name)}</code>
                ${a.description ? `<span style="color:var(--text-muted);"> ${escapeHtml(a.description)}</span>` : ''}
            </div>`).join('')}
        </div>` : '';

    const skills = d.skills || [];
    const skillHtml = skills.length ? `
        <div style="margin-top:12px;">
            <div style="font-size:12px;font-weight:600;margin-bottom:4px;">
                🎓 skills <span style="font-size:11px;color:var(--text-muted);font-weight:400;">${skills.length}</span>
            </div>
            ${skills.map(s => `<div style="font-size:11px;padding:2px 0 2px 8px;">
                ${escapeHtml(s.id)}
                ${s.stage_id ? `<code style="color:var(--text-muted);">${escapeHtml(s.stage_id)}</code>` : ''}
                <code style="color:var(--text-muted);">${escapeHtml(s.rel_path)}</code>
            </div>`).join('')}
        </div>` : '';

    const note = `
        <div style="font-size:11px;padding:6px 10px;border-radius:6px;margin-top:12px;
                    background:rgba(56,189,248,.08);color:var(--ads-c-38bdf8);">
            ℹ️ 这是 ADS 进程内的套件，不是 IDE Client 插件。启停看项目 traits，没有单独开关。
        </div>`;

    return `<div>${d.description ? `<p class="settings-description" style="margin-bottom:10px;">${escapeHtml(d.description)}</p>` : ''}
        ${meta}
        ${traitRows ? `<div style="margin-top:12px;"><div style="font-size:12px;font-weight:600;margin-bottom:4px;">required_traits</div>${traitRows}</div>` : ''}
        ${actionHtml}${skillHtml}${note}</div>`;
}

async function loadPluginList() {
    const container = document.getElementById('pluginList');
    if (!container) return;
    const showAll = !!document.getElementById('bundlePluginShowAll')?.checked;
    container.innerHTML = '<div class="empty-state-sm">扫描中...</div>';
    try {
        const resp = await requestRaw(`${API}/plugins${showAll ? '?all=true' : ''}`);
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const data = await resp.json();
        container._pluginData = data;
        _renderPluginList(container, data, showAll);
    } catch (e) {
        container.innerHTML = `<div class="empty-state-sm">扫描失败: ${escapeHtml(e.message)}</div>`;
    }
}

function _renderPluginList(container, data, showAll) {
    const controls = createRenderActions();
    const c = data.counts || {};

    // 「扫到 344 个」和「装了 23 个」必须分开说。市场目录是整仓克隆，
    // 把 344 当成"你有 344 个插件"是彻头彻尾的误导
    const summary = document.getElementById('pluginListSummary');
    if (summary) {
        summary.innerHTML = `
            <div style="display:flex;gap:14px;flex-wrap:wrap;font-size:11px;color:var(--text-muted);
                        padding:8px 10px;background:var(--bg-elevated);border-radius:6px;">
                <span title="enabledPlugins 里登记过、且开关是开的">已启用 <strong style="color:var(--ads-c-22c55e);">${c.enabled || 0}</strong></span>
                <span title="enabledPlugins 里登记过（含已禁用的）">已安装 <strong style="color:var(--text-primary);">${c.installed || 0}</strong></span>
                <span title="市场目录里扫到的全部，绝大多数你并没有安装">市场可见 <strong>${c.scanned || 0}</strong></span>
                ${showAll ? '' : `<span style="opacity:.8;">（仅显示已安装的 ${c.shown || 0} 个）</span>`}
            </div>`;
    }
    const tabCount = document.getElementById('bundleCountPlugins');
    if (tabCount) tabCount.textContent = c.installed ? ` ${c.installed}` : '';

    const groups = data.groups || [];
    if (!groups.length) {
        container.innerHTML = '<div class="empty-state-sm">未发现任何已安装的 Plugin</div>';
        return;
    }

    controls.mount(container, groups.map(g => {
        const rows = g.plugins.map(p => {
            // 三态：已启用 / 已装但关着 / 只是市场里有。第三种不是"用户关掉了"
            const st = !p.installed
                ? { label: '市场可见', color: 'var(--text-muted)', bg: 'var(--bg-elevated)',
                    hint: '该 Client 的 enabledPlugins 里没有它 —— 只是市场目录里存在，你并未安装' }
                : p.enabled
                ? { label: '✅ 已启用', color: '#22c55e', bg: 'rgba(34,197,94,.12)',
                    hint: '内容已带 Plugin 徽章出现在「Agent / 扩展」各面板' }
                : { label: '⚪ 已禁用', color: 'var(--text-muted)', bg: 'var(--bg-elevated)',
                    hint: '在该 Client 里装过但关掉了；ADS 不采纳它的内容' };

            const chips = Object.entries(p.counts || {})
                .map(([k, n]) => `<code class="mcp-tool-tag" style="font-size:10px;"
                        title="${escapeHtml(k)}">${_PLUGIN_CONTENT_ICONS[k] || '📄'} ${escapeHtml(k)} ${n}</code>`)
                .join('');

            const ver = p.version ? `<span class="skill-row-id" title="${escapeHtml(p.version)}">v${escapeHtml(p.version.split('-')[0])}</span>` : '';
            const arg = { key: p.key, cli: p.cli };
            return `
            <div class="skill-row pack-row-clickable" style="cursor:pointer;"
                 ${controls.click(() => showPluginDetail(arg))} title="点击查看内容明细">
                <div class="skill-row-info">
                    <div style="display:flex;align-items:center;flex-wrap:wrap;gap:4px;">
                        <span class="skill-row-name">🧩 ${escapeHtml(p.display_name || p.name)}</span>
                        <span style="font-size:10px;padding:1px 6px;border-radius:3px;background:${st.bg};color:${st.color};"
                              title="${escapeHtml(st.hint)}">${st.label}</span>
                        ${chips}
                    </div>
                    <span class="skill-row-id">${escapeHtml(p.name)} ${ver}</span>
                    ${p.description ? `<span class="skill-row-desc">${escapeHtml(p.description)}</span>` : ''}
                </div>
            </div>`;
        }).join('');

        return `<div style="margin-bottom:14px;">
            <div style="display:flex;align-items:center;gap:8px;margin-bottom:6px;padding:6px 8px;
                        background:var(--bg-elevated);border-radius:6px;cursor:pointer;user-select:none;"
                 ${controls.click((_event, node) => _toggleSourceGroup(node))}>
                <span style="font-size:10px;transition:transform .15s;" class="src-grp-chevron">▾</span>
                <span style="font-size:13px;font-weight:600;">${escapeHtml(g.cli_label)}</span>
                <code style="font-size:11px;color:var(--text-muted);">${escapeHtml(g.marketplace)}</code>
                <span style="font-size:11px;padding:1px 6px;border-radius:10px;background:rgba(234,179,8,.12);color:var(--ads-c-eab308);"
                      title="已启用 / 本组总数">${g.enabled_count} / ${g.count}</span>
            </div>
            <div class="src-grp-items">${rows}</div>
        </div>`;
    }).join(''));
}

async function showPluginDetail({ key, cli }) {
    const controls = createRenderActions();
    // 沿用 showExtensionDetail 的做法：弹窗按需建，不往 index.html 里再堆一份骨架
    let modal = document.getElementById('pluginDetailModal');
    if (!modal) {
        modal = document.createElement('div');
        modal.id = 'pluginDetailModal';
        modal.className = 'modal-overlay';
        controls.mount(modal, `
            <div class="modal" style="max-width:760px;width:90vw;max-height:84vh;display:flex;flex-direction:column;">
                <div class="modal-header">
                    <h3 id="pluginDetailTitle" style="margin:0;font-size:15px;">插件详情</h3>
                    <button class="btn-icon" ${controls.click(() => closeModal('pluginDetailModal'))}>&times;</button>
                </div>
                <div id="pluginDetailBody" style="flex:1;overflow-y:auto;padding:14px 18px;"></div>
            </div>`);
        modal.addEventListener('click', e => { if (e.target === modal) closeModal('pluginDetailModal'); });
        document.body.appendChild(modal);
    }
    const body = document.getElementById('pluginDetailBody');
    document.getElementById('pluginDetailTitle').textContent = '🧩 ' + key;
    body.innerHTML = '<div class="empty-state-sm">加载中...</div>';
    openModal('pluginDetailModal');
    try {
        const qs = new URLSearchParams({ key, ...(cli ? { cli } : {}) });
        const resp = await requestRaw(`${API}/plugins/detail?${qs}`);
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const d = await resp.json();
        document.getElementById('pluginDetailTitle').textContent = `🧩 ${d.display_name || d.name}`;
        body.innerHTML = _renderPluginDetailBody(d);
    } catch (e) {
        body.innerHTML = `<div class="empty-state-sm">加载失败: ${escapeHtml(e.message)}</div>`;
    }
}

function _renderPluginDetailBody(d) {
    const meta = [
        ['宿主 Client', d.cli_label || d.cli],
        ['市场', d.marketplace],
        ['版本', d.version || '—'],
        ['状态', !d.installed ? '市场可见（未安装）' : d.enabled ? '已启用' : '已禁用'],
        ['目录', d.path],
    ].map(([k, v]) => `
        <div style="display:flex;gap:8px;font-size:11px;padding:3px 0;">
            <span style="color:var(--text-muted);min-width:72px;">${escapeHtml(k)}</span>
            <code style="word-break:break-all;">${escapeHtml(String(v || '—'))}</code>
        </div>`).join('');

    const sections = Object.entries(d.contents || {}).map(([kind, items]) => `
        <div style="margin-top:12px;">
            <div style="font-size:12px;font-weight:600;margin-bottom:4px;">
                ${_PLUGIN_CONTENT_ICONS[kind] || '📄'} ${escapeHtml(kind)}
                <span style="font-size:11px;color:var(--text-muted);font-weight:400;">${items.length}</span>
            </div>
            ${items.map(it => `<div style="font-size:11px;padding:2px 0 2px 8px;">
                ${escapeHtml(it.name)} <code style="color:var(--text-muted);">${escapeHtml(it.rel_path)}</code>
            </div>`).join('')}
        </div>`).join('');

    // MCP 只列名字和 transport —— url / headers 后端刻意不返回（内网地址 + 可能的 token）
    const mcpHtml = (d.mcp_servers || []).length ? `
        <div style="margin-top:12px;">
            <div style="font-size:12px;font-weight:600;margin-bottom:4px;">🔌 mcp ${d.mcp_servers.length}</div>
            ${d.mcp_servers.map(m => `<div style="font-size:11px;padding:2px 0 2px 8px;">
                ${escapeHtml(m.name)}
                <code style="color:var(--text-muted);">${escapeHtml(m.transport)}</code>
                ${m.needs_auth ? `<span style="color:var(--ads-c-f59e0b);" title="凭证在宿主 Client 的保险库里，ADS 未持有该授权">🔒 需在 Client 侧授权</span>` : ''}
            </div>`).join('')}
        </div>` : '';

    const hooksHtml = (d.hook_events || []).length ? `
        <div style="margin-top:12px;">
            <div style="font-size:12px;font-weight:600;margin-bottom:4px;">🪝 hooks</div>
            <div style="font-size:11px;padding:2px 0 2px 8px;">
                ${d.hook_events.map(e => `<code class="mcp-tool-tag" style="font-size:10px;">${escapeHtml(e)}</code>`).join('')}
            </div>
        </div>` : '';

    const readonlyNote = `
        <div style="font-size:11px;padding:6px 10px;border-radius:6px;margin-top:12px;
                    background:rgba(234,179,8,.08);color:var(--ads-c-eab308);">
            ℹ️ ADS 只读取插件内容，不改动它。启停请在 ${escapeHtml(d.cli_label || d.cli)} 里操作。
        </div>`;

    return `<div>${d.description ? `<p class="settings-description" style="margin-bottom:10px;">${escapeHtml(d.description)}</p>` : ''}
        ${meta}${sections}${mcpHtml}${hooksHtml}${readonlyNote}</div>`;
}

// ==================== MCP 扩展 ====================

async function loadMCPStatus() {
    const container = document.getElementById('mcpServerList');
    if (!container) return;
    container.innerHTML = '<div class="empty-state-sm">加载中...</div>';
    try {
        if (projectState.currentProjectId) {
            const data = await api(`/projects/${projectState.currentProjectId}/mcp/all`);
            const wrapper = container.closest('.settings-card') || container.parentElement;
            _injectSourceFilter(wrapper, 'mcpServerList', data.counts, switchMcpSourceFilter);
            _injectSearchBox(wrapper, 'mcpServerList', switchMcpSourceFilter, '搜索 MCP 名称 / 工具 / 命令…');
            container._mcpData = data;
            _renderMcpView(container, data, 'all');
        } else {
            const resp = await requestRaw('/api/mcp/status');
            if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
            const status = await resp.json();
            _renderLegacyMcp(container, status.servers || {});
        }
    } catch (e) {
        container.innerHTML = `<div class="empty-state-sm">加载失败: ${escapeHtml(e.message)}</div>`;
    }
}

function switchMcpSourceFilter(source) {
    _setSourceFilter('mcpServerList', source);
    const container = document.getElementById('mcpServerList');
    if (container && container._mcpData) _renderMcpView(container, container._mcpData, source);
}

function _renderMcpView(container, data, source) {
    const statusClass = (s) => ({running:'success',disabled:'muted',not_started:'warning',error:'danger',stopped:'muted'}[s]||'muted');
    const statusLabel = (s) => ({running:'✅ 运行中',disabled:'⚪ 未启用',not_started:'⚠️ 未启动',error:'❌ 启动失败',stopped:'⏹️ 已停止'}[s]||s||'—');
    const renderItem = (srv, controls) => {
        const sm = _SOURCE_META[srv.source] || _SOURCE_META.builtin;
        const srcBadge = `<span style="font-size:10px;padding:1px 5px;border-radius:3px;background:${sm.bg};color:${sm.color};margin-left:4px;">${sm.label}${_srcSuffix(srv)}</span>`;
        const tools = srv.tools || [];
        const toolsHtml = tools.length
            ? `<div class="mcp-tools" style="margin-top:6px;"><span class="mcp-tools-label">暴露工具 (${tools.length})</span>${tools.map(t => `<code class="mcp-tool-tag">${escapeHtml(t)}</code>`).join(' ')}</div>` : '';
        // 企业 connector 的端点扫到了，但凭证在原 Client 的保险库里，ADS 没有那份
        // 授权。显示「⚪ 未启用」会让人以为是自己关的，说清真实原因
        const statusHtml = srv.needs_auth
            ? `<span class="mcp-server-status mcp-badge-warning" style="font-size:11px;"
                     title="ADS 未持有该服务的授权凭证；请在原 AgentClient 里登录使用">🔒 需在 Client 侧授权</span>`
            : srv.status
            ? `<span class="mcp-server-status mcp-badge-${statusClass(srv.status)}" style="font-size:11px;">${statusLabel(srv.status)}</span>`
            : (typeof srv.enabled === 'boolean'
                ? `<span class="mcp-server-status mcp-badge-${srv.enabled?'success':'muted'}" style="font-size:11px;">${srv.enabled?'✅ 已启用':'⚪ 未启用'}</span>`
                : '');
        const sniffedBadge = srv.sniffed
            ? `<span style="font-size:10px;padding:1px 5px;border-radius:3px;background:rgba(16,185,129,.14);color:var(--ads-c-10b981);" title="ADS 通过本机端口 /mcp 协议握手自动嗅探发现">🛰️ 自动嗅探</span>`
            : '';
        const transportBadge = srv.transport
            ? `<span style="font-size:10px;color:var(--text-muted);">${escapeHtml(srv.transport)}</span>` : '';
        const detailLines = [];
        if (srv.command) detailLines.push(`**Endpoint / Command**: \`${srv.command}\``);
        if (tools.length) detailLines.push(`**暴露工具 (${tools.length})**:\n\n` + tools.map(t => `- \`${t}\``).join('\n'));
        const clickData = {name:srv.name, description:srv.description||'', source:srv.source, pack_name:srv.pack_name||null, plugin_name:srv.plugin_name||null, marketplace:srv.marketplace||'', needs_auth:!!srv.needs_auth, file:srv.file||'', type:'MCP', emoji:'🔌', content:detailLines.join('\n\n')};
        return `<div class="mcp-server-card" style="margin-bottom:6px;cursor:pointer;" ${controls.click(() => showExtensionDetail(clickData))}>
            <div class="mcp-server-header" style="gap:8px;flex-wrap:wrap;">
                <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;min-width:0;">
                    <span class="mcp-server-name">🔌 ${escapeHtml(srv.name)}</span>${srcBadge}${sniffedBadge}${transportBadge}
                </div>
                <div style="display:flex;align-items:center;gap:6px;flex-shrink:0;">
                    ${statusHtml}
                </div>
            </div>
            ${srv.description ? `<div class="mcp-server-desc">${escapeHtml(srv.description)}</div>` : ''}
            ${srv.command ? `<div style="margin-bottom:2px;"><code style="font-size:10px;color:var(--text-muted);word-break:break-all;">${escapeHtml(srv.command)}</code></div>` : ''}
            ${toolsHtml}
        </div>`;
    };
    _renderSourceGroups(container, data, source, renderItem, {
        builtin: { icon: '🏠', title: '全局 MCP',  desc: '来自 backend/mcp_servers.json' },
        project: { icon: '📁', title: '项目 MCP',  desc: '自动嗅探到的本机 /mcp 服务，及项目 .ads/.cursor/.claude/.codebuddy 配置' },
        user:    { icon: '👤', title: '用户 MCP',  desc: '来自 ~/.codebuddy、~/.claude、~/.cursor 用户级配置' },
        pack:    { icon: '📦', title: 'Pack MCP',  desc: '已安装 ConfigPack 声明的 MCP 服务器' },
        plugin:  { icon: '🧩', title: 'Plugin MCP', desc: '各 Client 已启用插件声明的 MCP；企业 connector 需在原 Client 侧授权' },
    });
}

function _renderLegacyMcp(container, servers) {
    const controls = createRenderActions();
    const names = Object.keys(servers);
    if (!names.length) { container.innerHTML = '<div class="empty-state-sm">暂无 MCP server</div>'; return; }
    const statusClass = (s) => ({running:'success',disabled:'muted',not_started:'warning',error:'danger',stopped:'muted'}[s]||'muted');
    const statusLabel = (s) => ({running:'✅ 运行中',disabled:'⚪ 未启用',not_started:'⚠️ 未启动',error:'❌ 启动失败',stopped:'⏹️ 已停止'}[s]||s);
    controls.mount(container, names.map(name => {
        const s = servers[name];
        const tools = s.tools || [];
        const clickData = {name, description:s.description||'', source:'builtin', pack_name:null, type:'MCP', emoji:'🔌', content:s.error||''};
        return `<div class="mcp-server-card mcp-status-${statusClass(s.status)}" style="cursor:pointer;" ${controls.click(() => showExtensionDetail(clickData))}>
            <div class="mcp-server-header"><span class="mcp-server-name">🔌 ${escapeHtml(name)}</span><span class="mcp-server-status mcp-badge-${statusClass(s.status)}">${statusLabel(s.status)}</span></div>
            <div class="mcp-server-desc">${escapeHtml(s.description||'(无描述)')}</div>
            ${s.error?`<div class="mcp-error">⚠️ ${escapeHtml(s.error)}</div>`:''}
            ${tools.length?`<div class="mcp-tools"><div class="mcp-tools-label">暴露工具 (${tools.length})</div>${tools.map(t=>`<code class="mcp-tool-tag">${escapeHtml(t)}</code>`).join('')}</div>`:'<div class="mcp-tools-empty">(无工具)</div>'}
        </div>`;
    }).join(''));
}



// ==================== Skills 列表（Agent 配置页 → Skills Tab） ====================

// ==================== ConfigPack 管理 ====================

// ConfigPack 是本页唯一「一个 Tab 两个列表」的情况（已安装 / 可安装）。
// 两个列表装的是同一种东西，所以给整个 Tab 一个搜索框、同时过滤两边 ——
// 用户搜「ue5」时想知道的正是「装了没有」，拆成两个框反而要输两遍。
let _packsCache = null;
let _userPacksCache = [];

// 安装范围由面板里的 <select id="packInstallScope"> 决定；缺省仍是项目级，行为不变。
function _packInstallScope() {
    const sel = document.getElementById('packInstallScope');
    return sel ? sel.value : 'project';
}

// 切换范围时刷新两块列表的按钮文案，并记住选择（同一台机器下次打开仍是上次范围）
function onPackScopeChange() {
    const sel = document.getElementById('packInstallScope');
    if (!sel) return;
    try { localStorage.setItem('ads.packInstallScope', sel.value); } catch (e) { /* 隐私模式忽略 */ }
    if (_packsCache) _renderPacksView();
    if (_userPacksCache.length || document.getElementById('userPacksList')) loadUserPacks();
}

function _restorePackScope() {
    const sel = document.getElementById('packInstallScope');
    if (!sel) return;
    try {
        const saved = localStorage.getItem('ads.packInstallScope');
        if (saved === 'user' || saved === 'project') sel.value = saved;
    } catch (e) { /* 隐私模式忽略 */ }
}

async function loadProjectPacks() {
    // 用户级列表与项目无关，即使没选项目也要能加载
    loadUserPacks();
    if (!projectState.currentProjectId) return;
    const installedEl = document.getElementById('installedPacksList');
    if (!installedEl) return;

    installedEl.innerHTML = '<div class="empty-state-sm">加载中...</div>';

    try {
        const [installedData, availableData] = await Promise.all([
            api(`/projects/${projectState.currentProjectId}/packs`),
            api(`/projects/${projectState.currentProjectId}/packs/available`),
        ]);
        _packsCache = {
            installed: installedData.packs || [],
            available: availableData.packs || [],
        };
        _injectPackSearchBox();
        _renderPacksView();
        _applyPendingPackHighlight();
    } catch (e) {
        installedEl.innerHTML = `<div class="empty-state-sm">加载失败: ${escapeHtml(e.message)}</div>`;
    }
}

// ── 用户级 ConfigPack（~/.{cli}/，跨项目 / 多 CLI）──────────────────────────
async function loadUserPacks() {
    const el = document.getElementById('userPacksList');
    if (!el) return;
    try {
        const [installedData, availableData] = await Promise.all([
            api('/projects/packs/user'),
            api('/projects/packs/user/available'),
        ]);
        _userPacksCache = installedData.packs || [];
        const homeEl = document.getElementById('userPacksHome');
        if (homeEl && installedData.home) homeEl.textContent = installedData.home;
        _renderUserPacksView(_userPacksCache, availableData.packs || []);
    } catch (e) {
        // 403 = 用户级端点默认关闭（USER_PACK_INSTALL_ENABLED=false）或非本机访问，
        // 给出可操作的提示而不是笼统的「加载失败」。
        if (e.message && (e.message.includes('未启用') || e.message.includes('仅允许本机'))) {
            el.innerHTML = `<div class="empty-state-sm">用户级安装未启用：需在服务端设置 USER_PACK_INSTALL_ENABLED=true 并仅从本机访问。</div>`;
        } else {
            el.innerHTML = `<div class="empty-state-sm">加载失败: ${escapeHtml(e.message)}</div>`;
        }
    }
}

function _renderUserPacksView(installed, available) {
    const controls = createRenderActions();
    const el = document.getElementById('userPacksList');
    if (!el) return;
    const installedNames = new Set(installed.map(p => p.pack_name));

    const installedHtml = installed.length === 0
        ? '<div class="empty-state-sm" style="margin-bottom:10px;">尚未安装用户级 Pack</div>'
        : installed.map(p => `
            <div class="skill-row" style="margin-bottom:6px;">
                <div class="skill-row-info">
                    <span class="skill-row-name">📦 ${escapeHtml(p.display_name || p.pack_name)}</span>
                    <span class="skill-row-id">${escapeHtml(p.pack_name)}</span>
                    <span style="font-size:10px;color:var(--text-muted);">目标: ${escapeHtml((p.targets || []).join(', ') || '—')} · 安装于 ${escapeHtml((p.installed_at || '').slice(0, 16).replace('T', ' '))}</span>
                </div>
                <div class="skill-row-actions">
                    <button class="btn btn-xs btn-secondary" ${controls.click(() => installPack(p.pack_name, 'user'))} title="重新写入用户目录">↩ 重装</button>
                    <button class="btn btn-xs btn-ghost" ${controls.click(() => removeUserPack(p.pack_name, p.display_name || p.pack_name))} title="移除记录（不删用户目录文件）">✕</button>
                </div>
            </div>`).join('');

    const scopeSel = document.getElementById('packInstallScope');
    const scope = scopeSel ? scopeSel.value : 'project';
    const btnLabel = scope === 'user' ? '⬇ 装到用户目录' : '⬇ 安装';
    const availableHtml = available.length === 0
        ? ''
        : `<div style="margin-top:12px; border-top:1px solid var(--border-color); padding-top:10px;">
            <div style="font-size:11px; color:var(--text-muted); margin-bottom:6px;">可安装到用户目录（${available.length}）</div>
            ${available.map(p => `
                <div class="skill-row" style="margin-bottom:4px;">
                    <div class="skill-row-info">
                        <span class="skill-row-name">📦 ${escapeHtml(p.display_name || p.name)}</span>
                        ${p.description ? `<span class="skill-row-desc">${escapeHtml(p.description)}</span>` : ''}
                    </div>
                    <div class="skill-row-actions">
                        <button class="btn btn-xs btn-primary" ${controls.click(() => installPack(p.name, 'user'))}>${btnLabel}</button>
                    </div>
                </div>`).join('')}
          </div>`;

    controls.mount(el, installedHtml + availableHtml);
}

function _injectPackSearchBox() {
    // ConfigPack 面板已从「Agent / 扩展」搬到「套件与插件」页
    const panel = document.getElementById('bundle-panel-packs');
    if (!panel || panel.querySelector('#packSearchRow')) return;
    const row = document.createElement('div');
    row.id = 'packSearchRow';
    row.className = 'ext-search-row ext-search-row-standalone';
    row.innerHTML = `
        <input type="search" class="log-search-input ext-search-input" id="packSearchInput"
               placeholder="搜索 Pack 名称 / 描述 / 包含内容（agents、skills…）"

               title="空格分隔多个关键词（需同时命中）；同时过滤「已安装」和「可安装」两个列表；Esc 清空">
        <span class="ext-search-hint" id="packSearchHint"></span>`;
    bindSearchField(row.querySelector('input'), _onPackSearch);
    panel.insertBefore(row, panel.firstElementChild);
}

function _onPackSearch(value) {
    _extSearchQuery['packs'] = value;
    _renderPacksView();
}

function _renderPacksView() {
    const controls = createRenderActions();
    const installedEl = document.getElementById('installedPacksList');
    const availableEl = document.getElementById('availablePacksList');
    if (!installedEl || !_packsCache) return;

    const tokens = _extTokens(_extSearchQuery['packs']);
    const q = (_extSearchQuery['packs'] || '').trim();
    const allInstalled = _packsCache.installed;
    const allAvailable = _packsCache.available;
    const installed = allInstalled.filter(p => _extItemMatches(p, tokens));
    const available = allAvailable.filter(p => _extItemMatches(p, tokens));

    const tabCount = document.getElementById('bundleCountPacks');
    if (tabCount) tabCount.textContent = allInstalled.length ? ` ${allInstalled.length}` : '';

    // 安装按钮文案随「安装范围」变化；installPack 不带 forcedScope 时会读该选择器
    const _scope = _packInstallScope();
    const _installLabel = _scope === 'user' ? '⬇ 装到用户目录' : '⬇ 安装';

    const hint = document.getElementById('packSearchHint');
    if (hint) {
        const shown = installed.length + available.length;
        const total = allInstalled.length + allAvailable.length;
        hint.textContent = q ? `匹配 ${shown} / ${total}（已装 ${installed.length} · 可装 ${available.length}）` : '';
        hint.style.color = (q && shown === 0) ? 'var(--warning)' : 'var(--text-muted)';
    }

    // 已安装列表
    if (installed.length === 0) {
        installedEl.innerHTML = q
            ? `<div class="empty-state-sm">已安装的 Pack 里没有匹配「${escapeHtml(q)}」的</div>`
            : '<div class="empty-state-sm">未安装任何 ConfigPack</div>';
    } else {
            const migrationHint = `<div style="font-size:11px;padding:6px 10px;border-radius:6px;background:rgba(249,115,22,.08);color:var(--ads-c-f97316);margin-bottom:8px;">
                ⚠️ 套件文件现在安装到 <code>.codebuddy/packs/{pack名}/</code> 子目录。点击 <strong>↩ 重装</strong> 可将已有套件迁移到新路径。
            </div>`;
            controls.mount(installedEl, migrationHint + installed.map(p => {
                const ruleIds = p.enabled_rules || [];
                const skillIds = p.enabled_skills || [];
                let gatingBadge = '';
                if (ruleIds.length || skillIds.length) {
                    const parts = [];
                    if (ruleIds.length) parts.push(`rules: ${ruleIds.join(', ')}`);
                    if (skillIds.length) parts.push(`skills: ${skillIds.length}个`);
                    gatingBadge = `<span style="font-size:10px;padding:1px 6px;border-radius:3px;background:rgba(34,197,94,.12);color:var(--ads-c-22c55e);font-weight:500;" title="${escapeHtml(parts.join(' | '))}" >🎓 已激活</span>`;
                }
                return `
                <div class="skill-row pack-row-clickable" ${controls.click(() => showPackDetail(p.pack_name, p.display_name || p.pack_name))} style="cursor:pointer;" title="点击查看详情">
                    <div class="skill-row-info">
                        <div style="display:flex;align-items:center;flex-wrap:wrap;gap:4px;">
                            <span class="skill-row-name">📦 ${escapeHtml(p.display_name || p.name)}</span>
                            ${gatingBadge}
                            ${(p.contains || []).map(c => `<code class="mcp-tool-tag" style="font-size:10px;">${escapeHtml(c)}</code>`).join('')}
                        </div>
                        <span class="skill-row-id">${escapeHtml(p.pack_name)}</span>
                        ${p.description ? `<span class="skill-row-desc">${escapeHtml(p.description)}</span>` : ''}
                        <span style="font-size:10px;color:var(--text-muted);">安装于 ${escapeHtml((p.installed_at||'').slice(0,16).replace('T',' '))} · 目标: ${escapeHtml((p.targets||[]).join(', ') || '—')} · 路径: <code>.codebuddy/packs/${escapeHtml(p.pack_name)}/</code></span>
                    </div>
                    <div class="skill-row-actions" ${controls.click(event => event.stopPropagation())}>
                        <button class="btn btn-xs btn-secondary" ${controls.click(() => reinstallPack(p.pack_name))} title="重新安装（覆盖）">↩ 重装</button>
                        <button class="btn btn-xs btn-ghost" ${controls.click(() => removePack(p.pack_name, p.display_name || p.pack_name))} title="移除记录（不删文件）">✕</button>
                    </div>
                </div>`;
            }).join(''));
        }

        // 可安装列表
        if (availableEl) {
            if (available.length === 0) {
                availableEl.innerHTML = q
                    ? `<div class="empty-state-sm">可安装的 Pack 里没有匹配「${escapeHtml(q)}」的</div>`
                    : '<div class="empty-state-sm">所有 Pack 均已安装</div>';
            } else {
                controls.mount(availableEl, available.map(p => {
                    const score = p.match_score || 0;
                    const pct = Math.round(score * 100);
                    const isRec = p.is_recommended;
                    const matchedTraits = (p.matched_traits || []).join(', ');

                    // 颜色：100%=绿 ≥50%=橙 >0%=黄 0=灰
                    const barColor = pct === 100 ? '#22c55e' : pct >= 50 ? '#f97316' : pct > 0 ? '#eab308' : 'var(--border-color)';
                    const recBadge = isRec
                        ? `<span style="font-size:10px;padding:1px 6px;border-radius:3px;background:rgba(34,197,94,.15);color:var(--ads-c-22c55e);font-weight:600;">推荐</span>`
                        : '';

                    const matchBar = `
                        <div style="display:flex;align-items:center;gap:6px;margin-top:4px;">
                            <div style="flex:1;height:3px;background:var(--bg-elevated);border-radius:2px;overflow:hidden;">
                                <div style="width:${pct}%;height:100%;background:${barColor};border-radius:2px;transition:width .3s;"></div>
                            </div>
                            <span style="font-size:10px;color:${isRec ? barColor : 'var(--text-muted)'};min-width:28px;text-align:right;font-weight:${isRec?'600':'400'};">${pct}%</span>
                            ${matchedTraits ? `<span style="font-size:10px;color:var(--text-muted);opacity:.7;" title="${escapeHtml(matchedTraits)}">· ${escapeHtml(matchedTraits)}</span>` : ''}
                        </div>`;

                    return `
                    <div class="skill-row pack-row-clickable" data-pack-name="${escapeHtml(p.name)}" ${controls.click(() => showPackDetail(p.name, p.display_name || p.name))} style="cursor:pointer;${isRec ? 'border-left:3px solid '+barColor+';' : ''}" title="点击查看详情">
                        <div class="skill-row-info" style="flex:1;min-width:0;">
                            <div style="display:flex;align-items:center;flex-wrap:wrap;gap:4px;">
                                <span class="skill-row-name">📦 ${escapeHtml(p.display_name || p.name)}</span>
                                ${recBadge}
                                ${(p.contains || []).map(c => `<code class="mcp-tool-tag" style="font-size:10px;">${escapeHtml(c)}</code>`).join('')}
                            </div>
                            ${p.description ? `<span class="skill-row-desc">${escapeHtml(p.description)}</span>` : ''}
                            ${matchBar}
                        </div>
                        <div class="skill-row-actions" ${controls.click(event => event.stopPropagation())} style="flex-shrink:0;">
                            <button class="btn btn-xs btn-primary" ${controls.click(() => installPack(p.name))}>${_installLabel}</button>
                        </div>
                    </div>`;
                }).join(''));
            }
        }
}

async function installPack(packName, forcedScope) {
    const scope = forcedScope || _packInstallScope();
    // 用户级安装与当前项目无关，写 ~/.{cli}/，本机所有项目 / 4 个 CLI 通用
    const url = scope === 'user'
        ? `/projects/packs/user/${encodeURIComponent(packName)}/install`
        : `/projects/${projectState.currentProjectId}/packs/${encodeURIComponent(packName)}/install`;
    if (scope === 'project' && !projectState.currentProjectId) {
        showToast('请先选择项目，或把安装范围切换为「用户目录」', 'error');
        return;
    }
    if (scope === 'user' && !confirm(
        `把「${packName}」安装到用户目录？\n\n`
        + '会写入 ~/.claude/、~/.codebuddy/、~/.cursor/、~/.workbuddy/ 的原生目录，'
        + '对本机所有项目生效（部分 Pack 会追加到 ~/.claude/CLAUDE.md、合并 settings.json）。\n'
        + '已存在的同名文件会被覆盖。'
    )) return;
    try {
        const r = await api(url, { method: 'POST' });
        const targets = (r.installed_targets || []).join(', ');
        showToast(scope === 'user'
            ? `Pack「${packName}」已装到用户目录 [${targets}]，共 ${(r.copied_files || []).length} 个文件`
            : `Pack「${packName}」已安装`, 'success');
        loadProjectPacks();
    } catch (e) {
        showToast(`安装失败: ${e.message}`, 'error');
    }
}

async function reinstallPack(packName) {
    if (!projectState.currentProjectId) return;
    if (!confirm(`重新安装「${packName}」？已修改的配置文件会被追加/覆盖。`)) return;
    try {
        await api(`/projects/${projectState.currentProjectId}/packs/${encodeURIComponent(packName)}/install`, { method: 'POST' });
        showToast(`Pack「${packName}」已重新安装`, 'success');
        loadProjectPacks();
    } catch (e) {
        showToast(`重装失败: ${e.message}`, 'error');
    }
}

async function removePack(packName, displayName) {
    if (!projectState.currentProjectId) return;
    if (!confirm(`移除「${displayName}」的安装记录？\n（已 copy 到项目的文件不会被删除）`)) return;
    try {
        await api(`/projects/${projectState.currentProjectId}/packs/${encodeURIComponent(packName)}`, { method: 'DELETE' });
        showToast('记录已移除', 'success');
        loadProjectPacks();
    } catch (e) {
        showToast(`操作失败: ${e.message}`, 'error');
    }
}

async function removeUserPack(packName, displayName) {
    if (!confirm(`移除「${displayName}」的用户级安装记录？\n（~/.{cli}/ 下已 copy 的文件不会被删除）`)) return;
    try {
        await api(`/projects/packs/user/${encodeURIComponent(packName)}`, { method: 'DELETE' });
        showToast('用户级记录已移除', 'success');
        loadUserPacks();
    } catch (e) {
        showToast(`操作失败: ${e.message}`, 'error');
    }
}

// ── Pack 详情 Modal ──────────────────────────────────────────────────────────

const PACK_CATEGORY_META = {
    agents:   { label: 'Agents',   icon: '🤖' },
    commands: { label: 'Commands', icon: '⚡' },
    skills:   { label: 'Skills',   icon: '🎓' },
    mcps:     { label: 'MCPs',     icon: '🔌' },
    hooks:    { label: 'Hooks',    icon: '🪝' },
    rules:    { label: 'Rules',    icon: '📋' },
    scripts:  { label: 'Scripts',  icon: '📜' },
};

const SCOPE_LABEL = { shared: '共享', claude: 'Claude', codebuddy: 'Codebuddy' };
const COLOR_MAP = {
    red: '#ef4444', blue: '#3b82f6', green: '#22c55e', yellow: '#eab308',
    purple: '#a855f7', pink: '#ec4899', indigo: '#6366f1', teal: '#14b8a6',
    orange: '#f97316', gray: '#6b7280',
};

async function showPackDetail(packName, displayName) {
    const controls = createRenderActions();
    let modal = document.getElementById('packDetailModal');
    if (!modal) {
        modal = document.createElement('div');
        modal.id = 'packDetailModal';
        modal.className = 'modal-overlay';
        controls.mount(modal, `
            <div class="modal" style="max-width:900px;width:90vw;max-height:84vh;display:flex;flex-direction:column;">
                <div class="modal-header">
                    <h3 id="packDetailTitle" style="margin:0;font-size:15px;">Pack 详情</h3>
                    <div style="display:flex;gap:4px;align-items:center;">
                        <button class="btn-icon btn-maximize" title="最大化" ${controls.click(() => toggleModalMaximize('packDetailModal'))} style="font-size:14px;">&#x2922;</button>
                        <button class="btn-icon" ${controls.click(() => closeModal('packDetailModal'))}>&times;</button>
                    </div>
                </div>
                <div id="packDetailMeta" style="padding:10px 20px 8px;border-bottom:1px solid var(--border-color);flex-shrink:0;"></div>
                <div style="display:flex;flex:1;min-height:0;">
                    <div style="width:260px;flex-shrink:0;display:flex;flex-direction:column;border-right:1px solid var(--border-color);">
                        <div style="padding:5px 6px;flex-shrink:0;border-bottom:1px solid var(--border-color);">
                            <input id="packDetailFilter" type="text" placeholder="过滤..." ${controls.bind({input: _filterPackDetailList})} style="width:100%;box-sizing:border-box;font-size:12px;padding:4px 7px;border:1px solid var(--border-color);border-radius:4px;background:var(--bg-elevated);color:var(--text-primary);outline:none;">
                        </div>
                        <div id="packDetailList" style="flex:1;overflow-y:auto;padding:8px;"></div>
                    </div>
                    <div id="packDetailContent" style="flex:1;overflow-y:auto;padding:14px 18px;"></div>
                </div>
            </div>`);
        modal.addEventListener('click', e => { if (e.target === modal) closeModal('packDetailModal'); });
        document.body.appendChild(modal);
    }

    document.getElementById('packDetailTitle').textContent = `📦 ${displayName}`;
    document.getElementById('packDetailMeta').innerHTML = '';
    document.getElementById('packDetailList').innerHTML = '<div class="empty-state-sm">加载中...</div>';
    document.getElementById('packDetailContent').innerHTML = '';
    openModal('packDetailModal');

    try {
        const data = await api(`/projects/packs/${encodeURIComponent(packName)}/detail`);
        const { meta, categories } = data;

        // meta 区
        const tagsBadges = (meta.tags || []).map(t =>
            `<code class="mcp-tool-tag" style="font-size:10px;">${escapeHtml(t)}</code>`).join('');
        const targetsBadges = (meta.targets || []).map(t =>
            `<span style="font-size:10px;padding:1px 6px;border-radius:3px;background:rgba(99,102,241,.15);color:var(--ads-c-818cf8);">${escapeHtml(t)}</span>`).join('');
        document.getElementById('packDetailMeta').innerHTML = `
            ${meta.description ? `<p style="margin:0 0 6px;font-size:13px;color:var(--text-secondary);">${escapeHtml(meta.description)}</p>` : ''}
            <div style="display:flex;flex-wrap:wrap;gap:5px;align-items:center;">
                ${tagsBadges}${targetsBadges}
                ${meta.version ? `<span style="font-size:10px;color:var(--text-muted);">v${escapeHtml(meta.version)}</span>` : ''}
            </div>`;

        // 收集所有条目并构建左侧列表
        const catOrder = ['agents', 'commands', 'skills', 'rules', 'mcps', 'hooks', 'scripts'];
        const allItems = [];  // { catKey, item }

        let listHtml = '';
        for (const catKey of catOrder) {
            const items = categories[catKey];
            if (!items || items.length === 0) continue;
            const cm = PACK_CATEGORY_META[catKey] || { label: catKey, icon: '📄' };
            listHtml += `<div class="pack-cat-header" data-cat="${catKey}" ${controls.click(() => togglePackCat(catKey))} style="font-size:11px;font-weight:600;color:var(--text-muted);text-transform:uppercase;letter-spacing:.05em;padding:6px 6px 3px;cursor:pointer;user-select:none;display:flex;align-items:center;gap:4px;">
                <span class="pack-cat-chevron" style="font-size:10px;transition:transform .15s;">▾</span>${cm.icon} ${cm.label} (${items.length})</div>`;
            listHtml += `<div class="pack-cat-items" data-cat="${catKey}">`;
            for (const item of items) {
                const idx = allItems.length;
                allItems.push({ catKey, item });
                const accentColor = COLOR_MAP[item.color] || 'var(--border-color)';
                const emojiHtml = item.emoji ? `${escapeHtml(item.emoji)} ` : '';
                listHtml += `
                    <div class="pack-detail-list-item" data-idx="${idx}"
                         style="padding:7px 8px;border-radius:5px;cursor:pointer;border-left:3px solid ${accentColor};margin-bottom:3px;"
                         ${controls.click(() => selectPackItem(idx))}>
                        <div style="font-size:12px;font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${emojiHtml}${escapeHtml(item.name)}</div>
                        <div style="font-size:10px;color:var(--text-muted);margin-top:1px;">${escapeHtml(item.file)}</div>
                    </div>`;
            }
            listHtml += `</div>`;
        }

        if (allItems.length === 0) {
            listHtml = '<div class="empty-state-sm">暂无内容</div>';
        }

        controls.mount(document.getElementById('packDetailList'), listHtml);
        // 存到 modal 上供 selectPackItem 使用
        modal._packItems = allItems;
        modal._packName = packName;
        modal._collapsedCats = new Set();  // 初始全展开

        // 默认选中第一项
        if (allItems.length > 0) selectPackItem(0);

    } catch (e) {
        document.getElementById('packDetailList').innerHTML = `<div class="empty-state-sm">加载失败: ${escapeHtml(e.message)}</div>`;
    }
}

function togglePackCat(catKey) {
    const modal = document.getElementById('packDetailModal');
    if (!modal) return;
    if (!modal._collapsedCats) modal._collapsedCats = new Set();
    const itemsEl = modal.querySelector(`.pack-cat-items[data-cat="${catKey}"]`);
    const chevron = modal.querySelector(`.pack-cat-header[data-cat="${catKey}"] .pack-cat-chevron`);
    if (!itemsEl) return;
    const collapsed = modal._collapsedCats.has(catKey);
    if (collapsed) {
        modal._collapsedCats.delete(catKey);
        itemsEl.style.display = '';
        if (chevron) chevron.style.transform = '';
    } else {
        modal._collapsedCats.add(catKey);
        itemsEl.style.display = 'none';
        if (chevron) chevron.style.transform = 'rotate(-90deg)';
    }
}

function selectPackItem(idx) {
    const controls = createRenderActions();
    const modal = document.getElementById('packDetailModal');
    if (!modal || !modal._packItems) return;
    const { catKey, item } = modal._packItems[idx];

    // 高亮左侧选中项
    modal.querySelectorAll('.pack-detail-list-item').forEach((el, i) => {
        el.style.background = i === idx ? 'var(--bg-elevated)' : '';
    });

    const cm = PACK_CATEGORY_META[catKey] || { label: catKey, icon: '📄' };
    const scopeBadge = item.scope && item.scope !== 'shared'
        ? `<span style="font-size:10px;padding:1px 6px;border-radius:3px;background:rgba(234,179,8,.12);color:var(--ads-c-ca8a04);margin-left:6px;">${escapeHtml(SCOPE_LABEL[item.scope] || item.scope)}</span>`
        : '';
    const accentColor = COLOR_MAP[item.color] || 'var(--border-color)';
    const emojiHtml = item.emoji ? `${escapeHtml(item.emoji)} ` : '';

    // 完整文件路径：pack名/shared(或cli名)/类型/文件名
    const scopeDir = item.scope === 'shared' ? 'shared' : item.scope;
    const fullPath = `${modal._packName}/${scopeDir}/${item.file}`;

    // 剥掉 frontmatter，只渲染正文
    const rawContent = item.content || item.preview || '';
    const bodyText = rawContent.replace(/^---[\s\S]*?---\r?\n?/, '').trim();

    const contentEl = document.getElementById('packDetailContent');
    controls.mount(contentEl, `
        <div style="border-left:3px solid ${accentColor};padding-left:12px;margin-bottom:10px;">
            <div style="font-size:15px;font-weight:600;margin-bottom:3px;">${emojiHtml}${escapeHtml(item.name)}${scopeBadge}</div>
            ${item.description ? `<div style="font-size:12px;color:var(--text-secondary);">${escapeHtml(item.description)}</div>` : ''}
        </div>
        <div style="font-size:11px;color:var(--text-muted);margin-bottom:12px;display:flex;align-items:center;gap:6px;">
            <span style="opacity:.6;">${cm.icon} ${escapeHtml(cm.label)}</span>
            <span style="opacity:.4;">·</span>
            <code style="font-size:10px;background:var(--bg-elevated);padding:2px 6px;border-radius:3px;color:var(--text-secondary);">config_packs/${escapeHtml(fullPath)}</code>
            ${item.path ? `<button data-filepath="${escapeHtml(item.path)}" ${controls.click((_event, node) => openPathInExplorer(node.dataset.filepath))} title="在文件管理器中打开" style="padding:2px 6px;font-size:10px;border:1px solid var(--border-color);border-radius:3px;background:var(--bg-elevated);color:var(--text-muted);cursor:pointer;line-height:1;">📂</button>` : ''}
        </div>
        <div id="packDetailMdBody" class="md-preview md-compact"></div>`);

    // 按扩展名选渲染模式
    const mdBody = document.getElementById('packDetailMdBody');
    const fileExt = (item.file || '').split('.').pop().toLowerCase();
    const CODE_EXTS = { py: 'python', js: 'javascript', ts: 'typescript', sh: 'bash', json: 'json', cpp: 'cpp', cs: 'csharp', gd: 'gdscript', rs: 'rust', go: 'go', yaml: 'yaml', yml: 'yaml', toml: 'toml', html: 'html', css: 'css' };
    const codeLang = CODE_EXTS[fileExt];

    if (codeLang) {
        // 代码文件：用 hljs 语法高亮
        const pre = document.createElement('pre');
        const code = document.createElement('code');
        code.className = `language-${codeLang} hljs`;
        code.textContent = rawContent;
        pre.appendChild(code);
        pre.style.cssText = 'margin:0;border-radius:6px;border:1px solid var(--border-color);overflow-x:auto;';
        mdBody.appendChild(pre);
        if (window.hljs) hljs.highlightElement(code);
    } else if (window.marked && bodyText) {
        // Markdown 文件：用 marked 渲染
        try {
            mdBody.innerHTML = marked.parse(bodyText);
        } catch (e) {
            mdBody.textContent = bodyText;
        }
    } else {
        mdBody.textContent = bodyText || '（无内容）';
    }
}

function _filterPackDetailList() {
    const controls = createRenderActions();
    const modal = document.getElementById('packDetailModal');
    if (!modal || !modal._packItems) return;
    const q = (document.getElementById('packDetailFilter')?.value || '').trim().toLowerCase();
    const allItems = modal._packItems;
    const collapsed = modal._collapsedCats || new Set();
    // 过滤时自动展开（重置折叠状态）
    if (q) modal._collapsedCats = new Set();

    const catOrder = ['agents', 'commands', 'skills', 'rules', 'mcps', 'hooks', 'scripts'];
    let listHtml = '';
    let visibleCount = 0;
    for (const catKey of catOrder) {
        const filtered = [];
        for (let i = 0; i < allItems.length; i++) {
            if (allItems[i].catKey !== catKey) continue;
            if (q && !allItems[i].item.name.toLowerCase().includes(q)) continue;
            filtered.push({ item: allItems[i].item, idx: i });
        }
        if (!filtered.length) continue;
        const cm = PACK_CATEGORY_META[catKey] || { label: catKey, icon: '📄' };
        const isCollapsed = !q && collapsed.has(catKey);
        const chevronStyle = isCollapsed ? 'transform:rotate(-90deg);' : '';
        listHtml += `<div class="pack-cat-header" data-cat="${catKey}" ${controls.click(() => togglePackCat(catKey))} style="font-size:11px;font-weight:600;color:var(--text-muted);text-transform:uppercase;letter-spacing:.05em;padding:6px 6px 3px;cursor:pointer;user-select:none;display:flex;align-items:center;gap:4px;">
            <span class="pack-cat-chevron" style="font-size:10px;transition:transform .15s;${chevronStyle}">▾</span>${cm.icon} ${cm.label} (${filtered.length})</div>`;
        listHtml += `<div class="pack-cat-items" data-cat="${catKey}"${isCollapsed ? ' style="display:none;"' : ''}>`;
        for (const { item, idx } of filtered) {
            const accentColor = COLOR_MAP[item.color] || 'var(--border-color)';
            const emojiHtml = item.emoji ? `${escapeHtml(item.emoji)} ` : '';
            listHtml += `
                <div class="pack-detail-list-item" data-idx="${idx}"
                     style="padding:7px 8px;border-radius:5px;cursor:pointer;border-left:3px solid ${accentColor};margin-bottom:3px;"
                     ${controls.click(() => selectPackItem(idx))}>
                    <div style="font-size:12px;font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${emojiHtml}${escapeHtml(item.name)}</div>
                    <div style="font-size:10px;color:var(--text-muted);margin-top:1px;">${escapeHtml(item.file)}</div>
                </div>`;
            visibleCount++;
        }
        listHtml += `</div>`;
    }
    controls.mount(document.getElementById('packDetailList'), visibleCount
        ? listHtml
        : '<div style="font-size:11px;color:var(--text-muted);padding:8px 6px;">无匹配结果</div>');
}

const _SOURCE_META = {
    builtin:   { label: '内置',     color: '#6366f1', bg: 'rgba(99,102,241,.12)'  },
    project:   { label: '项目',     color: '#22c55e', bg: 'rgba(34,197,94,.12)'   },
    user:      { label: '用户',     color: '#0ea5e9', bg: 'rgba(14,165,233,.12)'  },
    pack:      { label: 'Pack',     color: '#f97316', bg: 'rgba(249,115,22,.12)'  },
    openspec:  { label: 'OpenSpec', color: '#a855f7', bg: 'rgba(168,85,247,.12)'  },
    // Plugin 和 Pack 同类（都是内容容器），但作用域不同：Pack 是项目级、可装可卸，
    // Plugin 是机器级、ADS 只读。颜色刻意挨着 Pack 的橙，提示是同一类东西。
    plugin:    { label: 'Plugin',   color: '#eab308', bg: 'rgba(234,179,8,.12)'   },
    claude:    { label: 'claude',    color: '#f59e0b', bg: 'rgba(245,158,11,.12)' },
    codebuddy: { label: 'codebuddy', color: '#ec4899', bg: 'rgba(236,72,153,.12)' },
    workbuddy: { label: 'workbuddy', color: '#14b8a6', bg: 'rgba(20,184,166,.12)' },
    cursor:    { label: 'cursor',    color: '#64748b', bg: 'rgba(100,116,139,.12)' },
};

/** 来源徽章后缀：标出这条是哪个容器带进来的（Pack 名 / Plugin 名）。
 *  Pack 和 Plugin 都是容器，光看「Plugin」不知道是哪个插件给的。 */
function _srcSuffix(item) {
    const owner = item.pack_name || item.plugin_name;
    return owner ? ' · ' + escapeHtml(owner) : '';
}

// ==================== Skill 跨 Client 兼容性标识 ====================
// 外部 CLI 目录（.cursor/.claude/...）的 Skill 能扫到 ≠ 能照原样跑：格式通用，但
// 正文常点名宿主自己的工具名。后端 skills/compat.py 静态判断，这里只负责渲染。
const _COMPAT_META = {
    native:    { label: '原生可执行', icon: '⚡', color: '#a855f7', bg: 'rgba(168,85,247,.12)',
                 hint: '声明了 x-runner，SkillRunner 可直接驱动执行' },
    portable:  { label: '可直接用',   icon: '✅', color: '#22c55e', bg: 'rgba(34,197,94,.12)',
                 hint: '纯知识型，无外部工具依赖，可直接注入使用' },
    degraded:  { label: '部分依赖',   icon: '⚠️', color: '#f59e0b', bg: 'rgba(245,158,11,.12)',
                 hint: '引用了别家 Client 的专有工具，可读但部分步骤会失效' },
    host_only: { label: '宿主专有',   icon: '⛔', color: '#ef4444', bg: 'rgba(239,68,68,.12)',
                 hint: '依赖原 Client 的运行时设施，脱离它基本无法使用' },
};

function _compatBadge(item, size) {
    const cm = _COMPAT_META[item && item.compat];
    if (!cm) return '';
    const n = (item.compat_reasons || []).length;
    const fs = size === 'sm' ? 10 : 11;
    const pad = size === 'sm' ? '1px 5px' : '2px 7px';
    const tip = n ? `${cm.hint}\n\n${item.compat_reasons.map(r => '• ' + r).join('\n')}` : cm.hint;
    return `<span title="${escapeHtml(tip)}"
        style="font-size:${fs}px;padding:${pad};border-radius:3px;background:${cm.bg};color:${cm.color};margin-left:4px;white-space:nowrap;">
        ${cm.icon} ${escapeHtml(cm.label)}</span>`;
}

// 标了 disable-model-invocation 的 Skill：注入链路会把它单独归组、不让模型自选。
// 和兼容性档位是两个正交的维度，所以单独一个徽标。
function _manualOnlyBadge(item, size) {
    if (!item || !item.manual_only) return '';
    const fs = size === 'sm' ? 10 : 11;
    const pad = size === 'sm' ? '1px 5px' : '2px 7px';
    const tip = '标了 disable-model-invocation：AI 不会主动加载，'
              + '只有你在消息里明确点名时才会用到它';
    return `<span title="${escapeHtml(tip)}"
        style="font-size:${fs}px;padding:${pad};border-radius:3px;background:rgba(100,116,139,.14);
               color:var(--ads-c-94a3b8);margin-left:4px;white-space:nowrap;">👆 仅显式调用</span>`;
}

export {
    _COMPAT_META,
    _SOURCE_META,
    _compatBadge,
    _manualOnlyBadge,
    _renderPacksView,
    _srcSuffix,
    loadAdsPluginList,
    loadMCPStatus,
    loadPluginList,
    loadProjectPacks,
    loadUserPacks,
    onPackScopeChange,
    switchBundleTab,
};
