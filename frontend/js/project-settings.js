import { closeModal, showToast } from './agents.js';
import { api, requestRaw } from './api.js';
import { loadDeliveryPage } from './delivery.js';
import { createRenderActions } from './dom/list-controls.js';
import { escHtml, escapeHtml } from './dom/text.js';
import { showProjectList, switchTab } from './navigation.js';
import { projectState } from './state.js';
import { formatDateTime, switchRepoBranch } from './workspace-files.js';

// ==================== Traits 查看器（Agent 配置页 → Traits Tab，v0.17 Phase A.6） ====================

async function loadTraitsView() {
    const taxDiv = document.getElementById('traitsTaxonomyList');
    const preDiv = document.getElementById('traitsPresetsList');
    if (!taxDiv || !preDiv) return;

    // 1. taxonomy
    taxDiv.innerHTML = '<div class="empty-state-sm">加载中...</div>';
    try {
        const resp = await requestRaw('/api/traits/taxonomy');
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const data = await resp.json();
        taxDiv.innerHTML = `
            <div style="font-size:12px; color:var(--text-muted); margin-bottom:10px;">
                共 ${data.total_dimensions} 维度，${data.total_values} 个 trait 值
            </div>
            ${data.dimensions.map(d => `
                <div class="mcp-server-card" style="border-left-color:var(--primary); padding:10px 12px;">
                    <div class="mcp-server-header">
                        <span class="mcp-server-name">${escapeHtml(d.dim)}</span>
                        <span class="mcp-server-status" style="background:var(--bg); color:var(--text-muted); font-weight:400;">${d.values.length} 个</span>
                    </div>
                    <div class="mcp-server-desc" style="font-size:12px; margin-bottom:6px;">${escapeHtml(d.description)}</div>
                    <div class="mcp-tools" style="gap:4px;">
                        ${d.values.map(v => `<code class="mcp-tool-tag" title="${escapeHtml(d.dim)}:${escapeHtml(v)}">${escapeHtml(v)}</code>`).join('')}
                    </div>
                </div>
            `).join('')}
        `;
    } catch (e) {
        taxDiv.innerHTML = `<div class="empty-state-sm">加载失败: ${escapeHtml(e.message)}</div>`;
    }

    // 2. presets
    preDiv.innerHTML = '<div class="empty-state-sm">加载中...</div>';
    try {
        const resp = await requestRaw('/api/traits/presets');
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const data = await resp.json();
        preDiv.innerHTML = `
            <div style="font-size:12px; color:var(--text-muted); margin-bottom:10px;">
                ${data.presets.length} 个 preset，${data.conflict_rules.length} 条冲突规则
            </div>
            ${data.presets.map(p => `
                <div class="mcp-server-card" style="border-left-color:var(--accent);">
                    <div class="mcp-server-header">
                        <span class="mcp-server-name">📦 ${escapeHtml(p.label)}</span>
                        <code style="font-size:11px; color:var(--text-muted);">${escapeHtml(p.preset_id)}</code>
                    </div>
                    <div class="mcp-server-desc">${escapeHtml(p.description)}</div>
                    <div class="mcp-tools">
                        <div class="mcp-tools-label">Traits</div>
                        ${p.traits.map(t => `<code class="mcp-tool-tag" style="background:rgba(163,113,247,0.1); border-color:rgba(163,113,247,0.4);">${escapeHtml(t)}</code>`).join('')}
                    </div>
                    <div class="mcp-tools" style="margin-top:6px;">
                        <div class="mcp-tools-label">Keywords</div>
                        ${p.keywords.slice(0, 6).map(k => `<code class="mcp-tool-tag" style="font-size:10px;">${escapeHtml(k)}</code>`).join('')}
                        ${p.keywords.length > 6 ? `<span style="font-size:11px; color:var(--text-muted);">+${p.keywords.length - 6}</span>` : ''}
                    </div>
                </div>
            `).join('')}
        `;
    } catch (e) {
        preDiv.innerHTML = `<div class="empty-state-sm">加载失败: ${escapeHtml(e.message)}</div>`;
    }
}

async function runTraitMatch() {
    const input = document.getElementById('traitsMatchInput');
    const resultDiv = document.getElementById('traitsMatchResult');
    if (!input || !resultDiv) return;

    const message = input.value.trim();
    if (!message) {
        resultDiv.innerHTML = '<div class="empty-state-sm">请输入消息</div>';
        return;
    }

    resultDiv.innerHTML = '<div class="empty-state-sm">匹配中...</div>';
    try {
        const resp = await requestRaw('/api/traits/match', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ message, top_n: 5 }),
        });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const data = await resp.json();

        if (!data.matches || data.matches.length === 0) {
            resultDiv.innerHTML = '<div class="empty-state-sm">无 preset 匹配（所有分数 &lt; 阈值 5）。LLM 会转为反问用户补齐维度。</div>';
            return;
        }

        resultDiv.innerHTML = data.matches.map((m, idx) => {
            const isTop = idx === 0;
            const rank = isTop ? '🥇' : (idx === 1 ? '🥈' : (idx === 2 ? '🥉' : `#${idx + 1}`));
            return `
                <div class="mcp-server-card" style="border-left-color:${isTop ? 'var(--success)' : 'var(--border)'}; margin-bottom:8px;">
                    <div class="mcp-server-header">
                        <span class="mcp-server-name">${rank} ${escapeHtml(m.label)} <code style="font-size:11px; color:var(--text-muted);">${escapeHtml(m.preset_id)}</code></span>
                        <span class="mcp-server-status mcp-badge-${isTop ? 'success' : 'muted'}">score ${m.score}</span>
                    </div>
                    <div class="mcp-tools" style="margin-top:4px;">
                        ${m.traits.map(t => `<code class="mcp-tool-tag">${escapeHtml(t)}</code>`).join('')}
                    </div>
                    ${m.matched_keywords.length > 0 ? `
                        <div style="margin-top:6px; font-size:11px; color:var(--text-muted);">
                            ✅ 命中: ${m.matched_keywords.map(k => escapeHtml(k)).join(' · ')}
                        </div>` : ''}
                    ${m.conflict_penalties.length > 0 ? `
                        <div style="margin-top:4px; font-size:11px; color:var(--danger, var(--ads-c-ea4a5a));">
                            ⚠️ 扣分: ${m.conflict_penalties.map(c => escapeHtml(c)).join(' · ')}
                        </div>` : ''}
                </div>
            `;
        }).join('');
    } catch (e) {
        resultDiv.innerHTML = `<div class="empty-state-sm">失败: ${escapeHtml(e.message)}</div>`;
    }
}

// ==================== 项目特征编辑器（v0.17 Phase E；合并进基本信息页） ====================

// 本地工作副本（未保存的 pending 状态）
let _projTraitsDraft = [];
let _projPresetDraft = null;
let _projTaxonomyCache = null;   // {dim: [values]}，缓存避免重复请求
let _projPresetsCache = null;    // [{preset_id, label, traits}, ...]

async function loadProjectTraitsEditor() {
    if (!projectState.currentProjectId) return;
    const listDiv = document.getElementById('projectTraitsList');
    const previewDiv = document.getElementById('projectTraitsPreview');
    if (listDiv) listDiv.innerHTML = '<div class="empty-state-sm">加载中...</div>';
    if (previewDiv) previewDiv.innerHTML = '<div class="empty-state-sm">加载中...</div>';

    // 1. 拉 taxonomy + presets（缓存）
    if (!_projTaxonomyCache) {
        try {
            const tax = await (await requestRaw('/api/traits/taxonomy')).json();
            _projTaxonomyCache = {};
            for (const d of (tax.dimensions || [])) {
                _projTaxonomyCache[d.dim] = d.values || [];
            }
        } catch (e) {
            _projTaxonomyCache = {};
            console.warn('taxonomy load failed', e);
        }
    }
    if (!_projPresetsCache) {
        try {
            const pre = await (await requestRaw('/api/traits/presets')).json();
            _projPresetsCache = pre.presets || [];
        } catch (e) {
            _projPresetsCache = [];
        }
    }

    // 2. 拉当前项目 traits
    try {
        const cur = await api(`/projects/${projectState.currentProjectId}/traits`);
        _projTraitsDraft = [...(cur.traits || [])];
        _projPresetDraft = cur.preset_id || null;
    } catch (e) {
        _projTraitsDraft = [];
        _projPresetDraft = null;
    }

    // 3. 填 preset select
    const presetSel = document.getElementById('traitsPresetSelect');
    if (presetSel) {
        presetSel.innerHTML = '<option value="">（无，自由组合）</option>' +
            _projPresetsCache.map(p => `<option value="${escapeHtml(p.preset_id)}" ${p.preset_id === _projPresetDraft ? 'selected' : ''}>${escapeHtml(p.label)}</option>`).join('');
    }

    // 4. 填维度下拉
    const dimSel = document.getElementById('traitAddDim');
    if (dimSel) {
        dimSel.innerHTML = '<option value="">维度</option>' +
            Object.keys(_projTaxonomyCache).map(d => `<option value="${escapeHtml(d)}">${escapeHtml(d)}</option>`).join('');
        dimSel.onchange = () => {
            const valSel = document.getElementById('traitAddVal');
            const values = _projTaxonomyCache[dimSel.value] || [];
            valSel.innerHTML = '<option value="">值</option>' +
                values.map(v => `<option value="${escapeHtml(v)}">${escapeHtml(v)}</option>`).join('');
        };
    }

    renderProjectTraitsList();
    refreshProjectTraitsPreview();
}

function renderProjectTraitsList() {
    const controls = createRenderActions();
    const listDiv = document.getElementById('projectTraitsList');
    if (!listDiv) return;
    if (_projTraitsDraft.length === 0) {
        listDiv.innerHTML = '<span style="color:var(--text-muted); font-size:12px;">（无 —— 添加至少 platform:* 和 category:* 让 SOP/Skill 能精准匹配）</span>';
        return;
    }
    const validSet = new Set();
    for (const [dim, vals] of Object.entries(_projTaxonomyCache || {})) {
        for (const v of vals) validSet.add(`${dim}:${v}`);
    }
    controls.mount(listDiv, _projTraitsDraft.map((t, i) => {
        const isUnknown = validSet.size > 0 && !validSet.has(t);
        const style = isUnknown
            ? 'background:rgba(245,158,11,0.15); border-color:rgba(245,158,11,0.5);'
            : 'background:rgba(163,113,247,0.1); border-color:rgba(163,113,247,0.4);';
        const warn = isUnknown ? ' title="不在 taxonomy 里的自定义 trait"' : '';
        return `<code class="mcp-tool-tag" style="${style}"${warn}>
            ${isUnknown ? '⚠ ' : ''}${escapeHtml(t)}
            <a style="margin-left:4px; cursor:pointer; color:var(--text-muted);" ${controls.click(() => removeProjectTrait(i))}>✕</a>
        </code>`;
    }).join(''));

    // unknowns 提示
    const unknowns = _projTraitsDraft.filter(t => validSet.size > 0 && !validSet.has(t));
    const span = document.getElementById('projectTraitsUnknowns');
    if (span) {
        span.textContent = unknowns.length ? `⚠ 含 ${unknowns.length} 个非 taxonomy trait，未来可能不被识别` : '';
    }
}

function addProjectTrait() {
    const dimSel = document.getElementById('traitAddDim');
    const valSel = document.getElementById('traitAddVal');
    if (!dimSel || !valSel) return;
    const dim = dimSel.value;
    const val = valSel.value;
    if (!dim || !val) {
        showToast('请选维度和值', 'warning');
        return;
    }
    const trait = `${dim}:${val}`;
    if (_projTraitsDraft.includes(trait)) {
        showToast('已有该 trait', 'warning');
        return;
    }
    _projTraitsDraft.push(trait);
    renderProjectTraitsList();
    refreshProjectTraitsPreview();
    // 重置值（维度保留便于连续添加）
    valSel.value = '';
}

function removeProjectTrait(index) {
    _projTraitsDraft.splice(index, 1);
    renderProjectTraitsList();
    refreshProjectTraitsPreview();
}

function applyPresetToTraits(presetId) {
    if (!presetId) {
        _projPresetDraft = null;
        return;
    }
    const p = (_projPresetsCache || []).find(x => x.preset_id === presetId);
    if (!p) return;
    // 合并：preset 的 traits 加进去（去重）
    for (const t of (p.traits || [])) {
        if (!_projTraitsDraft.includes(t)) _projTraitsDraft.push(t);
    }
    _projPresetDraft = presetId;
    renderProjectTraitsList();
    refreshProjectTraitsPreview();
    showToast(`已应用 preset: ${p.label}`, 'info');
}

async function refreshProjectTraitsPreview() {
    const div = document.getElementById('projectTraitsPreview');
    if (!div) return;
    if (_projTraitsDraft.length === 0) {
        div.innerHTML = '<div class="empty-state-sm">无 traits → 走默认 web SOP (5 阶段)</div>';
        return;
    }
    div.innerHTML = '<div class="empty-state-sm">组装中...</div>';
    try {
        const resp = await requestRaw('/api/projects/preview-assembly', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ traits: _projTraitsDraft, ticket_type: 'feature' }),
        });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const data = await resp.json();
        const cfg = data.effective_config || {};
        const stages = (cfg.sop && cfg.sop.stages) || [];
        const skillsFlat = [];
        for (const [ag, sks] of Object.entries(cfg.skills_by_agent || {})) {
            for (const s of (sks || [])) skillsFlat.push(`${ag}→${s.id}`);
        }
        const warnings = data.warnings || [];
        const suggestions = data.suggestions || [];

        div.innerHTML = `
            <div style="margin-bottom:8px;"><strong>SOP (${stages.length} 阶段)</strong>：${stages.map(s => escapeHtml(s.name || s.id)).join(' → ')}</div>
            ${(cfg.sop && cfg.sop.fragments_activated && cfg.sop.fragments_activated.length)
                ? `<div style="font-size:12px; color:var(--text-muted); margin-bottom:6px;">激活 fragments: ${cfg.sop.fragments_activated.map(f => escapeHtml(f)).join(', ')}</div>` : ''}
            ${skillsFlat.length
                ? `<div><strong>Skill 注入</strong>：${skillsFlat.map(s => `<code style="font-size:10px;background:var(--bg-elevated);padding:1px 5px;border-radius:3px;margin-right:3px;">${escapeHtml(s)}</code>`).join('')}</div>`
                : '<div style="color:var(--text-muted); font-size:12px;">Skill：无匹配</div>'}
            ${warnings.length
                ? `<div style="margin-top:6px; color:var(--warning); font-size:12px;">⚠️ ${warnings.map(w => escapeHtml(w)).join('; ')}</div>` : ''}
            ${suggestions.length
                ? `<div style="margin-top:4px; color:var(--text-muted); font-size:11px;">💡 ${suggestions.map(s => escapeHtml(s.hint)).join(' / ')}</div>` : ''}
        `;
    } catch (e) {
        div.innerHTML = `<div class="empty-state-sm">预览失败: ${escapeHtml(e.message)}</div>`;
    }
}

async function saveProjectTraits() {
    if (!projectState.currentProjectId) return;
    try {
        const result = await api(`/projects/${projectState.currentProjectId}/traits`, {
            method: 'PATCH',
            body: {
                traits: _projTraitsDraft,
                preset_id: _projPresetDraft || null,
            },
        });
        const unknowns = result.unknowns || [];
        const msg = unknowns.length
            ? `已保存 ${(result.traits || []).length} 个 traits（含 ${unknowns.length} 个非 taxonomy，SOP 会忽略它们）`
            : `已保存 ${(result.traits || []).length} 个 traits，orchestrator 规则已刷新`;
        showToast(msg, 'success');
    } catch (e) {
        showToast(`保存失败: ${e.message}`, 'error');
    }
}

// ==================== UE 项目配置（v0.18 Phase B） ====================

async function loadProjectUEConfig() {
    if (!projectState.currentProjectId) return;
    const card = document.getElementById('ueConfigCard');
    if (!card) return;

    try {
        const cfg = await api(`/projects/${projectState.currentProjectId}/ue-config`);
        // 非 UE 项目不显示本 card
        if (!cfg.is_ue_project) {
            card.style.display = 'none';
            return;
        }
        card.style.display = '';

        // 加载引擎下拉（复用 /api/ue-engines/detect）
        const engineSel = document.getElementById('ueConfigEngine');
        if (engineSel) {
            try {
                const data = await api('/ue-engines/detect');
                const engines = data.engines || [];
                const currentPath = cfg.ue_engine_path || '';
                engineSel.innerHTML = ['<option value="">(未指定)</option>']
                    .concat(engines.map(e => {
                        const sel = e.path === currentPath ? 'selected' : '';
                        const ubt = e.has_ubt ? '' : ' ⚠无UBT';
                        return `<option value="${escapeHtml(e.path)}" data-version="${escapeHtml(e.version)}" data-type="${escapeHtml(e.type)}" ${sel}>${escapeHtml(e.version)} [${e.type}]${ubt} — ${escapeHtml(e.path)}</option>`;
                    })).join('');
                // 当前路径不在列表里（比如已删除的引擎），补一项
                if (currentPath && !engines.some(e => e.path === currentPath)) {
                    engineSel.innerHTML += `<option value="${escapeHtml(currentPath)}" selected>${escapeHtml(currentPath)} (当前保存值，本机未检测到)</option>`;
                }
            } catch (e) {
                engineSel.innerHTML = `<option value="${escapeHtml(cfg.ue_engine_path || '')}" selected>${escapeHtml(cfg.ue_engine_path || '(加载引擎列表失败)')}</option>`;
            }
        }

        document.getElementById('ueConfigUproject').value = cfg.uproject_path || '';
        document.getElementById('ueConfigTarget').value = cfg.ue_target_name || '';
        document.getElementById('ueConfigPlatform').value = cfg.ue_target_platform || 'Win64';
        document.getElementById('ueConfigBuildConfig').value = cfg.ue_target_config || 'Development';
    } catch (e) {
        console.warn('loadProjectUEConfig 失败:', e);
        card.style.display = 'none';
    }
}

async function saveProjectUEConfig() {
    if (!projectState.currentProjectId) return;
    const engineSel = document.getElementById('ueConfigEngine');
    const engineOpt = engineSel?.selectedOptions[0];
    const enginePath = engineSel?.value || '';
    const engineVersion = engineOpt?.dataset?.version || '';
    const engineType = engineOpt?.dataset?.type || '';

    const body = {
        ue_engine_path: enginePath,
        ue_engine_version: engineVersion,
        ue_engine_type: engineType,
        uproject_path: (document.getElementById('ueConfigUproject')?.value || '').trim(),
        ue_target_name: (document.getElementById('ueConfigTarget')?.value || '').trim(),
        ue_target_platform: document.getElementById('ueConfigPlatform')?.value || 'Win64',
        ue_target_config: document.getElementById('ueConfigBuildConfig')?.value || 'Development',
    };

    try {
        await api(`/projects/${projectState.currentProjectId}/ue-config`, {
            method: 'PATCH',
            body,
        });
        showToast('UE 配置已保存', 'success');
    } catch (e) {
        showToast(`保存失败: ${e.message}`, 'error');
    }
}

// ==================== 侧栏分组抽屉 ====================

const NAV_GROUPS = {
    tickets:   { tabs: ['board', 'ticket-list', 'ticket-graph', 'bugs'], defaultTab: 'board' },
    flow:      { tabs: ['flow', 'roadmap', 'cicd'], defaultTab: 'flow' },
    files:     { tabs: ['repo'], defaultTab: 'repo' },
    agent:     { tabs: ['agents', 'settings-agents', 'bundles'], defaultTab: 'agents' },
    knowledge: { tabs: ['settings-knowledge', 'settings-assets'], defaultTab: 'settings-knowledge' },
    settings:  { tabs: ['stats', 'logs', 'settings-general', 'settings-repo', 'settings-sop', 'settings-danger'], defaultTab: 'stats' },
};

function _navGroupEls(groupId) {
    return {
        header: document.querySelector(`.nav-item-group[data-nav-group="${groupId}"]`),
        drawer: document.getElementById(`${groupId}Drawer`),
        arrow: document.getElementById(`${groupId}Arrow`),
        meta: NAV_GROUPS[groupId],
    };
}

function _syncNavGroupForTab(tab) {
    for (const [groupId, meta] of Object.entries(NAV_GROUPS)) {
        if (!meta.tabs.includes(tab)) continue;
        const { header, drawer, arrow } = _navGroupEls(groupId);
        header?.classList.add('active');
        drawer?.classList.add('open');
        arrow?.classList.add('expanded');
        break;
    }
}

/** 切换侧栏分组抽屉；展开且当前不在该组时切到默认子页 */
function toggleNavGroup(groupId) {
    const { drawer, arrow, meta } = _navGroupEls(groupId);
    if (!drawer || !meta) return;

    const isOpen = drawer.classList.toggle('open');
    arrow?.classList.toggle('expanded', isOpen);
    if (!isOpen) return;

    const activeSub = drawer.querySelector('.nav-sub-item.active');
    if (!activeSub) switchTab(meta.defaultTab);
}

function toggleTicketsPanel() { toggleNavGroup('tickets'); }
function toggleSettingsPanel() { toggleNavGroup('settings'); }

/** 加载基本信息设置 */
function loadSettingsGeneral() {
    if (!projectState.currentProject) return;
    const p = projectState.currentProject;
    document.getElementById('settingsProjectName').value = p.name || '';
    document.getElementById('settingsProjectDesc').value = p.description || '';
    document.getElementById('settingsTechStack').value = p.tech_stack || '';
    document.getElementById('settingsProjectStatus').value = p.status || 'active';
    document.getElementById('settingsProjectId').value = p.id || '';
    document.getElementById('settingsCreatedAt').value = formatDateTime(p.created_at) || '';
    const workflow = p.git_workflow || (p.mode === 'manual' ? 'manual' : 'managed');
    document.getElementById('settingsGitWorkflow').value = workflow;
    document.getElementById('settingsGitWorkflow').onchange = updateGitPolicyHint;
    document.getElementById('settingsGitAutoPush').checked = Boolean(p.git_auto_push ?? (workflow === 'managed'));
    updateGitPolicyHint();
}

function updateGitPolicyHint() {
    const workflow = document.getElementById('settingsGitWorkflow').value;
    const push = document.getElementById('settingsGitAutoPush');
    push.disabled = workflow === 'manual';
    if (push.disabled) push.checked = false;
    document.getElementById('settingsGitPolicyHint').textContent = {
        manual: '由你提交、合并和推送。工单、试玩和构建仍可运行。',
        local: '仅提交本次产物，不自动创建分支或合并；主分支不会直接自动推送。',
        managed: '按需求使用 feat 和 develop 分支，按原流程合并主分支。关闭推送可让合并仅保存在本地。'
    }[workflow];
}

/** 加载仓库设置 */
async function loadSettingsRepo() {
    if (!projectState.currentProject) return;
    const p = projectState.currentProject;
    document.getElementById('settingsRepoPath').value = p.git_repo_path || '默认路径';

    // 渲染工作路径列表
    _renderWorkingPaths(p);

    // 并行加载三个独立区域
    await Promise.all([
        loadRemotes(),
        refreshRepoStatus(),
        loadBranchInfo(),
    ]);
}

/** 渲染工作路径列表（主路径 + extra_paths） */
function _renderWorkingPaths(p) {
    const controls = createRenderActions();
    const el = document.getElementById('workingPathsList');
    if (!el) return;

    const mainPath = p.git_repo_path || '';
    let extraPaths = [];
    try {
        extraPaths = JSON.parse(p.extra_paths || '[]') || [];
    } catch { extraPaths = []; }

    if (!mainPath && extraPaths.length === 0) {
        el.innerHTML = '<div class="wp-empty-state">暂无工作路径</div>';
        return;
    }

    const rows = [];

    if (mainPath) {
        rows.push(`
            <div class="working-path-row">
                <span class="wp-badge primary">主路径</span>
                <span class="wp-path" title="${escapeHtml(mainPath)}">${escapeHtml(mainPath)}</span>
                <span class="wp-meta">通过上方"本地仓库路径"修改</span>
                <div class="wp-actions">
                    <button class="btn btn-xs" ${controls.click(() => copyToClipboard(mainPath))} title="复制">📋</button>
                </div>
            </div>`);
    }

    for (let i = 0; i < extraPaths.length; i++) {
        const ep = extraPaths[i];
        const path  = ep.path || ep;
        const label = ep.label || '';
        const vcs   = ep.vcs || '';
        const rw    = ep.writable === false ? '只读' : '';
        const meta  = [label, vcs, rw].filter(Boolean).join(' · ') || '附加';
        const idx   = i;

        rows.push(`
            <div class="working-path-row" id="wp-row-${idx}">
                <span class="wp-badge extra">${escapeHtml(meta)}</span>
                <span class="wp-path" id="wp-text-${idx}" title="${escapeHtml(path)}">${escapeHtml(path)}</span>
                <div class="wp-actions" id="wp-actions-${idx}">
                    <button class="btn btn-xs" ${controls.click(() => startEditExtraPath(idx))} title="编辑">✏️</button>
                    <button class="btn btn-xs btn-danger" ${controls.click(() => deleteExtraPath(idx))} title="删除">🗑</button>
                    <button class="btn btn-xs" ${controls.click(() => copyToClipboard(path))} title="复制">📋</button>
                </div>
                <div class="wp-actions" id="wp-edit-actions-${idx}" style="display:none;">
                    <button class="btn btn-xs btn-primary" ${controls.click(() => saveExtraPathEdit(idx))} title="保存">✅</button>
                    <button class="btn btn-xs" ${controls.click(() => cancelExtraPathEdit(idx))} title="取消">❌</button>
                </div>
            </div>`);
    }

    // 添加路径按钮区域
    rows.push(`<div id="wp-add-area" class="wp-add-area" style="display:none;">
        <input type="text" id="wp-add-input" placeholder="输入绝对路径，例: D:/Projects/MyPlugin" />
        <input type="text" id="wp-add-label" placeholder="标签（可选）" style="flex:0.4;min-width:80px;" />
        <button class="btn btn-sm btn-primary" ${controls.click(() => addExtraPath())}>✅ 添加</button>
        <button class="btn btn-sm" ${controls.click(() => cancelAddExtraPath())}>取消</button>
    </div>`);

    rows.push(`<div id="wp-add-btn-row" style="margin-top:6px;">
        <button class="btn btn-xs" ${controls.click(() => showAddExtraPath())}>+ 添加路径</button>
    </div>`);

    controls.mount(el, rows.join(''));

    // 持久化保存按钮（仅在 extra_paths 有变更时需要）
    _updateSaveAllButton(p);
}

/** 更新"保存全部"按钮状态 */
function _updateSaveAllButton(p) {
    const el = document.getElementById('wp-save-all-area');
    // 检查是否有待保存的变更
    const hasEdits = document.getElementById('wp-save-all-area')?.dataset.pending === 'true';
    if (hasEdits) return; // 按钮已存在

    // 首次渲染时不显示，只有编辑后显示
}

/** 开始编辑额外路径 */
function startEditExtraPath(idx) {
    const row = document.getElementById(`wp-row-${idx}`);
    const textEl = document.getElementById(`wp-text-${idx}`);
    const actionsEl = document.getElementById(`wp-actions-${idx}`);
    const editActionsEl = document.getElementById(`wp-edit-actions-${idx}`);
    if (!row || !textEl || !actionsEl || !editActionsEl) return;

    const currentPath = textEl.textContent.trim();
    textEl.outerHTML = `<input type="text" class="wp-edit-input" id="wp-edit-input-${idx}" value="${escapeHtml(currentPath)}" />`;
    actionsEl.style.display = 'none';
    editActionsEl.style.display = 'flex';
}

/** 取消编辑额外路径 */
function cancelExtraPathEdit(idx) {
    const row = document.getElementById(`wp-row-${idx}`);
    const inputEl = document.getElementById(`wp-edit-input-${idx}`);
    const actionsEl = document.getElementById(`wp-actions-${idx}`);
    const editActionsEl = document.getElementById(`wp-edit-actions-${idx}`);
    if (!row || !inputEl || !actionsEl || !editActionsEl) return;

    inputEl.outerHTML = `<span class="wp-path" id="wp-text-${idx}" title="${escapeHtml(inputEl.defaultValue)}">${escapeHtml(inputEl.defaultValue)}</span>`;
    actionsEl.style.display = 'flex';
    editActionsEl.style.display = 'none';
}

/** 保存编辑后的额外路径 */
function saveExtraPathEdit(idx) {
    const inputEl = document.getElementById(`wp-edit-input-${idx}`);
    const actionsEl = document.getElementById(`wp-actions-${idx}`);
    const editActionsEl = document.getElementById(`wp-edit-actions-${idx}`);
    if (!inputEl || !actionsEl || !editActionsEl) return;

    const newVal = inputEl.value.trim();
    if (!newVal) { showToast('路径不能为空', 'error'); return; }

    const pathText = escapeHtml(newVal);
    inputEl.outerHTML = `<span class="wp-path" id="wp-text-${idx}" title="${pathText}">${pathText}</span>`;
    actionsEl.style.display = 'flex';
    editActionsEl.style.display = 'none';

    _markWorkingPathsDirty();
}

/** 删除额外路径 */
function deleteExtraPath(idx) {
    if (!confirm('确认删除此工作路径？')) return;
    const row = document.getElementById(`wp-row-${idx}`);
    if (row) row.remove();
    _markWorkingPathsDirty();
}

/** 显示添加路径输入框 */
function showAddExtraPath() {
    document.getElementById('wp-add-area').style.display = 'flex';
    document.getElementById('wp-add-btn-row').style.display = 'none';
    document.getElementById('wp-add-input').focus();
}

/** 取消添加路径 */
function cancelAddExtraPath() {
    document.getElementById('wp-add-area').style.display = 'none';
    document.getElementById('wp-add-btn-row').style.display = '';
    document.getElementById('wp-add-input').value = '';
    document.getElementById('wp-add-label').value = '';
}

/** 添加额外路径到列表 */
function addExtraPath() {
    const controls = createRenderActions();
    const inputEl = document.getElementById('wp-add-input');
    const labelEl = document.getElementById('wp-add-label');
    const path = (inputEl?.value || '').trim();
    if (!path) { showToast('路径不能为空', 'error'); return; }

    const label = (labelEl?.value || '').trim();
    const meta = label || '附加';

    const listEl = document.getElementById('workingPathsList');
    if (!listEl) return;

    // 区分大小写去重
    const existingPaths = new Set();
    listEl.querySelectorAll('.wp-path').forEach(el => {
        const t = (el.title || el.textContent || '').trim().replace(/\\/g, '/');
        if (t) existingPaths.add(t);
    });
    const normalizedNew = path.replace(/\\/g, '/');
    const exists = Array.from(existingPaths).some(p => {
        return p.replace(/\\/g, '/') === normalizedNew;
    });
    if (exists) { showToast('路径已存在', 'warning'); return; }

    // 用全局计数器生成稳定 idx，兼容 startEditExtraPath/deleteExtraPath 的 ID 查找模式
    if (typeof _wpNewCounter === 'undefined') { window._wpNewCounter = 0; }
    const idx = `new-${window._wpNewCounter++}`;

    const newRow = document.createElement('div');
    newRow.className = 'working-path-row';
    newRow.id = `wp-row-${idx}`;
    controls.mount(newRow, `
        <span class="wp-badge extra">${escapeHtml(meta)}</span>
        <span class="wp-path" id="wp-text-${idx}" title="${escapeHtml(path)}">${escapeHtml(path)}</span>
        <div class="wp-actions" id="wp-actions-${idx}">
            <button class="btn btn-xs" ${controls.click(() => startEditExtraPath(idx))} title="编辑">✏️</button>
            <button class="btn btn-xs btn-danger" ${controls.click(() => deleteExtraPath(idx))} title="删除">🗑</button>
            <button class="btn btn-xs" ${controls.click(() => copyToClipboard(path))} title="复制">📋</button>
        </div>
        <div class="wp-actions" id="wp-edit-actions-${idx}" style="display:none;">
            <button class="btn btn-xs btn-primary" ${controls.click(() => saveExtraPathEdit(idx))} title="保存">✅</button>
            <button class="btn btn-xs" ${controls.click(() => cancelExtraPathEdit(idx))} title="取消">❌</button>
        </div>`);

    // 插入到添加区域之前
    const addArea = document.getElementById('wp-add-area');
    if (addArea && addArea.parentNode === listEl) {
        listEl.insertBefore(newRow, addArea);
    } else {
        const addBtnRow = document.getElementById('wp-add-btn-row');
        if (addBtnRow && addBtnRow.parentNode === listEl) {
            listEl.insertBefore(newRow, addBtnRow);
        }
    }

    cancelAddExtraPath();
    _markWorkingPathsDirty();
}

/** 标记工作路径有未保存的变更，显示"保存全部"按钮 */
function _markWorkingPathsDirty() {
    const controls = createRenderActions();
    let area = document.getElementById('wp-save-all-area');
    if (area) {
        area.style.display = 'flex';
        return;
    }
    const el = document.getElementById('workingPathsList');
    if (!el) return;
    area = document.createElement('div');
    area.id = 'wp-save-all-area';
    area.className = 'wp-add-area';
    area.style.cssText = 'justify-content:flex-end;';
    controls.mount(area, `
        <span style="font-size:11px;color:var(--warning);">⚠ 路径有变更，请保存</span>
        <button class="btn btn-sm btn-primary" ${controls.click(() => saveAllExtraPaths())}>💾 保存全部</button>`);
    el.appendChild(area);
}

/** 保存所有 extra_paths 变更到后端 */
async function saveAllExtraPaths() {
    // 收集当前所有额外路径（除了主路径行）
    const listEl = document.getElementById('workingPathsList');
    if (!listEl) return;

    const newPaths = [];
    // 优先使用 data 属性标记过的新行以及 DOM 顺序
    const rows = listEl.querySelectorAll('.working-path-row');
    for (const row of rows) {
        const pathEl = row.querySelector('.wp-path');
        if (!pathEl) continue;

        const badgeEl = row.querySelector('.wp-badge');
        const badgeText = (badgeEl?.textContent || '').trim();

        // 额外路径行：不是主路径行
        if (badgeText === '主路径') continue;

        const path = (pathEl.title || pathEl.textContent || '').trim();
        if (!path) continue;

        // 尝试从 badge 还原 label
        const meta = (badgeEl?.textContent || '').trim();
        const entry = { path };
        if (meta && meta !== '附加') {
            entry.label = meta;
        }
        newPaths.push(entry);
    }

    if (!projectState.currentProjectId) return;

    try {
        const data = await api(`/projects/${projectState.currentProjectId}/extra-paths`, {
            method: 'PATCH',
            body: { extra_paths: newPaths }
        });

        // 更新 currentProject 缓存
        if (projectState.currentProject) {
            projectState.currentProject.extra_paths = JSON.stringify(data.extra_paths || newPaths);
        }

        // 移除保存按钮
        const area = document.getElementById('wp-save-all-area');
        if (area) area.remove();

        // 重渲染以规整索引
        if (projectState.currentProject) _renderWorkingPaths(projectState.currentProject);

        showToast('工作路径已保存', 'success');
    } catch (e) {
        showToast(`保存失败: ${e.message}`, 'error');
    }
}

/** 加载 Remote 列表（GET /git/remotes） */
async function loadRemotes() {
    if (!projectState.currentProjectId) return;
    const container = document.getElementById('remotesList');
    if (!container) return;
    try {
        const data = await api(`/projects/${projectState.currentProjectId}/git/remotes`);
        _renderRemotes(data);
    } catch (e) {
        container.innerHTML = `<span style="color:var(--danger);font-size:12px;">加载失败: ${e.message}</span>`;
    }
}

function _renderRemotes(data) {
    const controls = createRenderActions();
    const container = document.getElementById('remotesList');
    if (!container) return;
    const { remotes = [], push_remote } = data;

    // 更新 badge
    const badge = document.getElementById('pushRemoteBadge');
    const nameEl = document.getElementById('currentPushRemoteName');
    if (badge && nameEl) {
        nameEl.textContent = push_remote || 'origin';
        badge.style.display = remotes.length ? '' : 'none';
    }

    if (!remotes.length) {
        container.innerHTML = '<span style="color:var(--text-muted);font-size:12px;">暂无 Remote 配置</span>';
        return;
    }

    controls.mount(container, remotes.map(r => `
        <div class="remote-row">
            <span class="remote-name">${escapeHtml(r.name)}</span>
            <span class="remote-url" title="${escapeHtml(r.url)}">${escapeHtml(r.url)}</span>
            <span class="remote-actions">
                ${r.is_push_default
                    ? `<span class="push-default-tag">📤 Push 默认</span>`
                    : `<button class="btn btn-xs btn-outline" ${controls.click(() => setPushRemote(r.name))}>设为默认</button>`
                }
                <button class="btn btn-xs" ${controls.click(() => window.open(r.url.replace(/\.git$/, ''),'_blank'))} title="在浏览器中打开">🔗</button>
                <button class="btn btn-xs btn-danger-outline" ${controls.click(() => deleteRemote(r.name))} title="删除">✕</button>
            </span>
        </div>
    `).join(''));
}

function toggleAddRemote(btn) {
    const section = document.getElementById('addRemoteSection');
    if (!section) return;
    const open = section.style.display !== 'none';
    section.style.display = open ? 'none' : 'block';
    if (btn) btn.textContent = open ? '＋ 添加 Remote' : '－ 取消';
    if (!open) document.getElementById('newRemoteName')?.focus();
}

/** 添加 Remote */
async function addRemote() {
    const name = (document.getElementById('newRemoteName').value || '').trim();
    const url  = (document.getElementById('newRemoteUrl').value  || '').trim();
    if (!name) { showToast('请填写 Remote 名称', 'error'); return; }
    if (!url)  { showToast('请填写 Remote URL', 'error'); return; }
    try {
        const data = await api(`/projects/${projectState.currentProjectId}/git/remotes`, {
            method: 'POST', body: { name, url }
        });
        document.getElementById('newRemoteName').value = '';
        document.getElementById('newRemoteUrl').value  = '';
        // 收起添加区域
        const section = document.getElementById('addRemoteSection');
        const btn = document.querySelector('.add-remote-toggle');
        if (section) section.style.display = 'none';
        if (btn) btn.textContent = '＋ 添加 Remote';
        _renderRemotes(data);
        showToast(`Remote "${name}" 已添加`, 'success');
    } catch (e) {
        showToast(`添加失败: ${e.message}`, 'error');
    }
}

/** 删除 Remote */
async function deleteRemote(name) {
    if (!confirm(`确认删除 Remote "${name}"？`)) return;
    try {
        const data = await api(`/projects/${projectState.currentProjectId}/git/remotes/${encodeURIComponent(name)}`, {
            method: 'DELETE'
        });
        _renderRemotes(data);
        showToast(`Remote "${name}" 已删除`, 'success');
    } catch (e) {
        showToast(`删除失败: ${e.message}`, 'error');
    }
}

/** 设置默认 Push Remote */
async function setPushRemote(name) {
    if (!confirm(`将 Push 默认 Remote 切换为 "${name}"？\nAI 提交代码时将 push 到此 Remote。`)) return;
    try {
        const data = await api(`/projects/${projectState.currentProjectId}/git/push-remote`, {
            method: 'PUT', body: { remote_name: name }
        });
        _renderRemotes(data);
        showToast(`Push 默认已切换为 "${name}"`, 'success');
    } catch (e) {
        showToast(`切换失败: ${e.message}`, 'error');
    }
}

/** 加载分支列表和合并操作（v0.19.1 升级：树形视图 + ahead/behind + 最近提交） */
async function loadBranchInfo() {
    const controls = createRenderActions();
    if (!projectState.currentProjectId) return;
    const container = document.getElementById('branchInfoContainer');
    if (!container) return;
    try {
        const data = await api(`/projects/${projectState.currentProjectId}/git/branches/tree`);
        const branches = data.branches || [];
        const current = data.current || '?';
        const names = branches.map(b => b.name);

        let html = `<div style="margin-bottom:10px;">
            <span style="font-size:12px; color:var(--text-muted);">当前分支:</span>
            <span class="req-branch-tag">🌿 ${escHtml(current)}</span>
            <span style="font-size:11px; color:var(--text-muted); margin-left:8px;">共 ${branches.length} 分支</span>
        </div>`;

        if (branches.length > 0) {
            // 构建 parent → children 映射
            const byName = Object.fromEntries(branches.map(b => [b.name, b]));
            const childrenOf = {};
            const roots = [];
            for (const b of branches) {
                if (b.parent && byName[b.parent]) {
                    (childrenOf[b.parent] = childrenOf[b.parent] || []).push(b);
                } else {
                    roots.push(b);
                }
            }
            // 每个分组内按最近提交时间降序
            const byTimeDesc = (a, b) =>
                (b.last_commit_at || '').localeCompare(a.last_commit_at || '');
            roots.sort(byTimeDesc);
            for (const k of Object.keys(childrenOf)) childrenOf[k].sort(byTimeDesc);

            html += `<div class="branch-tree">`;
            const visited = new Set();
            const walk = (b, depth) => {
                if (visited.has(b.name)) return '';
                visited.add(b.name);
                const isCurrent = b.name === current;
                const aheadBehind = (b.ahead || b.behind)
                    ? `<span class="branch-ab" title="相对 ${escHtml(b.upstream || b.parent || 'base')}">
                          ${b.ahead ? `<span class="ab-ahead">↑${b.ahead}</span>` : ''}
                          ${b.behind ? `<span class="ab-behind">↓${b.behind}</span>` : ''}
                       </span>`
                    : '';
                const lastTime = b.last_commit_at ? _fmtRelTime(b.last_commit_at) : '';
                const subject = b.last_commit_subject || '';
                const sha = b.last_commit_sha || '';
                let node = `<div class="branch-node" style="--depth:${depth}"
                                 data-name="${escHtml(b.name)}"
                                 ${controls.click(() => switchRepoBranch(b.name))}>
                    <span class="branch-icon">${isCurrent ? '🌿' : '🌱'}</span>
                    <span class="branch-name ${isCurrent ? 'current' : ''}">${escHtml(b.name)}</span>
                    ${aheadBehind}
                    <span class="branch-meta">
                        ${sha ? `<code>${escHtml(sha)}</code>` : ''}
                        ${subject ? `<span class="branch-subj" title="${escHtml(subject)}">${escHtml(subject.slice(0, 56))}${subject.length > 56 ? '…' : ''}</span>` : ''}
                        ${lastTime ? `<span class="branch-time">${escHtml(lastTime)}</span>` : ''}
                    </span>
                </div>`;
                const kids = childrenOf[b.name] || [];
                for (const k of kids) node += walk(k, depth + 1);
                return node;
            };
            for (const r of roots) html += walk(r, 0);
            html += `</div>`;
        }

        // 合并操作按钮（保留原功能）
        const hasDevelop = names.includes('develop');
        const mainBranch = names.includes('main') ? 'main' : (names.includes('master') ? 'master' : null);
        if (hasDevelop && mainBranch) {
            html += `<div style="margin-top:16px; display:flex; gap:8px;">
                <button class="btn btn-primary btn-sm" ${controls.click(() => mergeBranch('develop', mainBranch))}>
                    🔀 develop → ${mainBranch}（发布上线）
                </button>
            </div>`;
        }

        controls.mount(container, html);
    } catch (e) {
        container.innerHTML = `<span style="color:var(--text-muted); font-size:12px;">分支信息加载失败：${escHtml(e.message || '')}</span>`;
    }
}

/** 分支树辅助：ISO 时间 → 相对时间（几分钟前 / x 天前） */
function _fmtRelTime(iso) {
    if (!iso) return '';
    try {
        const diff = Date.now() - new Date(iso).getTime();
        if (diff < 60000) return '刚刚';
        if (diff < 3600000) return Math.floor(diff / 60000) + ' 分钟前';
        if (diff < 86400000) return Math.floor(diff / 3600000) + ' 小时前';
        if (diff < 2592000000) return Math.floor(diff / 86400000) + ' 天前';
        return Math.floor(diff / 2592000000) + ' 个月前';
    } catch { return ''; }
}

/** 触发分支合并 */
async function mergeBranch(source, target) {
    if (!confirm(`确认合并 ${source} → ${target}？`)) return;
    try {
        const res = await api(`/projects/${projectState.currentProjectId}/git/merge`, {
            method: 'POST',
            body: { source, target },
        });
        if (res.success) {
            showToast(`合并成功: ${source} → ${target} (${res.commit})`, 'success');
            loadBranchInfo();
        } else {
            showToast(`合并失败: ${res.error}`, 'error');
        }
    } catch (e) {
        showToast(`合并失败: ${e.message}`, 'error');
    }
}

// ==================== SOP 流程配置 ====================

// SOP 编辑器状态
let _sopEditMode = false;
let _sopDraft = null;        // 编辑中的完整 config（未保存）
let _sopEditingIdx = null;   // 当前 modal 正在编辑的 stage index，-1 表示新增

async function loadSOPFlow() {
    const controls = createRenderActions();
    const container = document.getElementById('sopFlowChart');
    const infoEl = document.getElementById('sopInfo');
    if (!container) return;

    try {
        // 编辑模式下用本地 draft，非编辑模式从后端拉
        let stages, meta;
        if (_sopEditMode && _sopDraft) {
            stages = (_sopDraft.stages || []).map(s => ({ ...s }));
            meta = {
                name: _sopDraft.name || '',
                version: _sopDraft.version || '',
                stage_count: stages.length,
                description: _sopDraft.description || '',
            };
        } else {
            const data = await api('/sop');
            meta = data.metadata || {};
            stages = data.stages || [];
        }

        // 元信息
        infoEl.innerHTML = `
            <div style="display:flex;gap:16px;font-size:13px;color:var(--text-muted);">
                <span><strong>流程名称:</strong> ${escapeHtml(meta.name || '-')}</span>
                <span><strong>版本:</strong> ${meta.version || '-'}</span>
                <span><strong>阶段数:</strong> ${meta.stage_count || stages.length}</span>
            </div>
            <p style="font-size:12px;color:var(--text-muted);margin-top:4px;">${escapeHtml(meta.description || '')}</p>
        `;

        if (stages.length === 0) {
            container.innerHTML = '<div class="empty-state"><p>无流程定义</p></div>';
            return;
        }

        // 分离主流程和打回流程
        const mainStages = stages.filter(s => !['rework', 'fix_issues'].includes(s.id));
        const rejectStages = stages.filter(s => ['rework', 'fix_issues'].includes(s.id));

        // SVG 流程图
        const nodeW = 160, nodeH = 70, gapX = 40, gapY = 30;
        const totalW = mainStages.length * (nodeW + gapX) + 40;
        const totalH = nodeH * 2 + gapY * 3 + 60;

        const agentColors = {
            ArchitectAgent: '#3b82f6', DevAgent: '#10b981', ProductAgent: '#f59e0b',
            TestAgent: '#8b5cf6', ReviewAgent: '#ec4899', DeployAgent: '#ef4444',
        };

        let svg = `<svg width="${totalW}" height="${totalH}" viewBox="0 0 ${totalW} ${totalH}" style="max-width:100%;overflow:auto;">`;
        svg += `<defs><marker id="arrowhead" markerWidth="8" markerHeight="6" refX="8" refY="3" orient="auto"><polygon points="0 0, 8 3, 0 6" fill="var(--text-muted)"/></marker>`;
        svg += `<marker id="arrowred" markerWidth="8" markerHeight="6" refX="8" refY="3" orient="auto"><polygon points="0 0, 8 3, 0 6" fill="#ef4444"/></marker></defs>`;

        // 画主流程节点
        mainStages.forEach((s, i) => {
            const x = 20 + i * (nodeW + gapX);
            const y = 30;
            const color = agentColors[s.agent] || '#64748b';

            // 节点框
            svg += `<rect x="${x}" y="${y}" width="${nodeW}" height="${nodeH}" rx="8" fill="var(--bg-elevated)" stroke="${color}" stroke-width="2"/>`;
            // 阶段名
            svg += `<text x="${x + nodeW/2}" y="${y + 22}" text-anchor="middle" font-size="13" font-weight="600" fill="var(--text)">${escapeHtml(s.name)}</text>`;
            // Agent 名
            svg += `<text x="${x + nodeW/2}" y="${y + 40}" text-anchor="middle" font-size="11" fill="${color}">${escapeHtml(s.agent)}</text>`;
            // 触发状态
            svg += `<text x="${x + nodeW/2}" y="${y + 55}" text-anchor="middle" font-size="9" fill="var(--text-muted)">${escapeHtml(s.trigger_on)}</text>`;

            // 箭头到下一个
            if (i < mainStages.length - 1) {
                const x2 = x + nodeW;
                const x3 = x2 + gapX;
                svg += `<line x1="${x2}" y1="${y + nodeH/2}" x2="${x3}" y2="${y + nodeH/2}" stroke="var(--text-muted)" stroke-width="1.5" marker-end="url(#arrowhead)"/>`;
            }
        });

        // 画打回箭头
        rejectStages.forEach(rs => {
            const fromStage = mainStages.find(s => s.success_status === rs.trigger_on || s.reject_status === rs.trigger_on);
            const toStage = mainStages.find(s => s.id === 'development' || s.trigger_on === rs.success_status);

            if (fromStage && toStage) {
                const fromIdx = mainStages.indexOf(fromStage);
                const toIdx = mainStages.indexOf(toStage);
                if (fromIdx >= 0 && toIdx >= 0) {
                    const fx = 20 + fromIdx * (nodeW + gapX) + nodeW / 2;
                    const fy = 30 + nodeH;
                    const tx = 20 + toIdx * (nodeW + gapX) + nodeW / 2;
                    const ty = 30 + nodeH;
                    const curveY = fy + 40 + Math.abs(fromIdx - toIdx) * 15;

                    svg += `<path d="M${fx},${fy} C${fx},${curveY} ${tx},${curveY} ${tx},${ty}" fill="none" stroke="#ef4444" stroke-width="1.5" stroke-dasharray="4,3" marker-end="url(#arrowred)"/>`;
                    svg += `<text x="${(fx+tx)/2}" y="${curveY - 5}" text-anchor="middle" font-size="10" fill="#ef4444">${escapeHtml(rs.name)}</text>`;
                }
            }
        });

        svg += '</svg>';

        // 阶段详情表格（编辑模式多一列操作按钮）
        const opCol = _sopEditMode ? '<th style="width:160px;">操作</th>' : '';
        let table = `<table class="sop-table"><thead><tr><th>阶段</th><th>Agent</th><th>触发状态</th><th>成功状态</th><th>打回</th><th>说明</th>${opCol}</tr></thead><tbody>`;
        stages.forEach((s, idx) => {
            const color = agentColors[s.agent] || '#64748b';
            let opCell = '';
            if (_sopEditMode) {
                const upDisabled = idx === 0 ? 'disabled' : '';
                const downDisabled = idx === stages.length - 1 ? 'disabled' : '';
                opCell = `<td>
                    <button class="btn btn-xs" ${controls.click(() => moveStage(idx, -1))} ${upDisabled} title="上移">↑</button>
                    <button class="btn btn-xs" ${controls.click(() => moveStage(idx, 1))} ${downDisabled} title="下移">↓</button>
                    <button class="btn btn-xs" ${controls.click(() => openStageEditor(idx))} title="编辑">✏️</button>
                    <button class="btn btn-xs" ${controls.click(() => deleteStage(idx))} title="删除">🗑️</button>
                </td>`;
            }
            table += `<tr>
                <td><strong>${escapeHtml(s.name || s.id)}</strong><br><code style="font-size:10px;color:var(--text-muted);">${escapeHtml(s.id)}</code></td>
                <td><span style="color:${color};font-weight:500;">${escapeHtml(s.agent)}</span></td>
                <td><code>${escapeHtml(s.trigger_on)}</code></td>
                <td><code>${escapeHtml(s.success_status || '-')}</code></td>
                <td>${s.reject_goto ? `<span style="color:var(--ads-c-ef4444);">→ ${escapeHtml(s.reject_goto)}</span>` : '-'}</td>
                <td style="color:var(--text-muted);font-size:12px;">${escapeHtml(s.description || '')}</td>
                ${opCell}
            </tr>`;
        });
        table += '</tbody></table>';

        controls.mount(container, svg + table);
    } catch (e) {
        container.innerHTML = `<div class="empty-state"><p>加载失败: ${escapeHtml(e.message)}</p></div>`;
    }
}

async function reloadSOP() {
    try {
        const res = await api('/sop/reload', { method: 'POST' });
        showToast(`SOP 已重载: ${res.name}`, 'success');
        loadSOPFlow();
    } catch (e) {
        showToast(`重载失败: ${e.message}`, 'error');
    }
}

// -------------------- SOP 编辑器 --------------------

async function toggleSOPEditMode() {
    if (!_sopEditMode) {
        // 进入编辑：拉完整配置作为 draft
        try {
            const cfg = await api('/sop/config');
            if (!cfg || !cfg.stages) {
                showToast('拉取完整 SOP 配置失败', 'error');
                return;
            }
            // 深拷贝（避免编辑影响原始）
            _sopDraft = JSON.parse(JSON.stringify(cfg));
            _sopEditMode = true;
            _updateSOPButtons();
            loadSOPFlow();
        } catch (e) {
            showToast(`进入编辑失败: ${e.message}`, 'error');
        }
    } else {
        // 退出编辑 → 等同于放弃修改
        discardSOPChanges();
    }
}

function _updateSOPButtons() {
    const btnEdit = document.getElementById('sopBtnEdit');
    const btnAdd = document.getElementById('sopBtnAddStage');
    const btnDiscard = document.getElementById('sopBtnDiscard');
    const btnSave = document.getElementById('sopBtnSave');
    if (!btnEdit) return;
    if (_sopEditMode) {
        btnEdit.textContent = '✅ 退出编辑';
        btnAdd.style.display = '';
        btnDiscard.style.display = '';
        btnSave.style.display = '';
    } else {
        btnEdit.textContent = '✏️ 编辑';
        btnAdd.style.display = 'none';
        btnDiscard.style.display = 'none';
        btnSave.style.display = 'none';
    }
}

function discardSOPChanges() {
    if (_sopEditMode) {
        // 有改动就二次确认
        if (!confirm('放弃所有未保存的修改？')) return;
    }
    _sopEditMode = false;
    _sopDraft = null;
    _sopEditingIdx = null;
    _updateSOPButtons();
    loadSOPFlow();
}

function moveStage(idx, delta) {
    if (!_sopDraft || !_sopDraft.stages) return;
    const arr = _sopDraft.stages;
    const newIdx = idx + delta;
    if (newIdx < 0 || newIdx >= arr.length) return;
    [arr[idx], arr[newIdx]] = [arr[newIdx], arr[idx]];
    loadSOPFlow();
}

function deleteStage(idx) {
    if (!_sopDraft || !_sopDraft.stages) return;
    const s = _sopDraft.stages[idx];
    if (!confirm(`删除阶段「${s.name || s.id}」？\n该操作需点击"保存并重载"后才生效。`)) return;
    _sopDraft.stages.splice(idx, 1);
    loadSOPFlow();
}

function openStageEditor(idx) {
    if (!_sopDraft || !_sopDraft.stages) return;
    _sopEditingIdx = idx;
    const s = _sopDraft.stages[idx] || {};
    _fillStageForm(s);
    document.getElementById('sopStageModalTitle').textContent = '编辑阶段';
    document.getElementById('sopStageModal').classList.add('active');
}

function openStageEditorNew() {
    _sopEditingIdx = -1;
    _fillStageForm({});
    document.getElementById('sopStageModalTitle').textContent = '新增阶段';
    document.getElementById('sopStageModal').classList.add('active');
}

function _fillStageForm(s) {
    document.getElementById('sopStageId').value = s.id || '';
    document.getElementById('sopStageName').value = s.name || '';
    document.getElementById('sopStageAgent').value = s.agent || 'ArchitectAgent';
    document.getElementById('sopStageAction').value = s.action || '';
    document.getElementById('sopStageTriggerOn').value = s.trigger_on || '';
    document.getElementById('sopStageSuccessStatus').value = s.success_status || '';
    document.getElementById('sopStageRejectStatus').value = s.reject_status || '';
    document.getElementById('sopStageRejectGoto').value = s.reject_goto || '';
    document.getElementById('sopStageDescription').value = s.description || '';
    document.getElementById('sopStagePassThreshold').value = (s.pass_threshold ?? '');
}

function saveStageFromModal() {
    const id = document.getElementById('sopStageId').value.trim();
    const name = document.getElementById('sopStageName').value.trim();
    const agent = document.getElementById('sopStageAgent').value;
    const action = document.getElementById('sopStageAction').value.trim();
    const triggerOn = document.getElementById('sopStageTriggerOn').value.trim();
    const successStatus = document.getElementById('sopStageSuccessStatus').value.trim();

    if (!id || !name || !agent || !action || !triggerOn || !successStatus) {
        showToast('必填字段: id / 中文名 / Agent / Action / 触发状态 / 成功状态', 'error');
        return;
    }

    const newStage = { id, name, agent, action, trigger_on: triggerOn, success_status: successStatus };

    const rejectStatus = document.getElementById('sopStageRejectStatus').value.trim();
    const rejectGoto = document.getElementById('sopStageRejectGoto').value.trim();
    const description = document.getElementById('sopStageDescription').value.trim();
    const ptVal = document.getElementById('sopStagePassThreshold').value;

    if (rejectStatus) newStage.reject_status = rejectStatus;
    if (rejectGoto) newStage.reject_goto = rejectGoto;
    if (description) newStage.description = description;
    if (ptVal !== '') newStage.pass_threshold = Number(ptVal);

    // 保留现有的 config 嵌套字段（新增则为空 dict）
    if (_sopEditingIdx >= 0) {
        const existing = _sopDraft.stages[_sopEditingIdx] || {};
        if (existing.config) newStage.config = existing.config;
        // id 重复校验（排除自己）
        const dupe = _sopDraft.stages.some((s, i) => i !== _sopEditingIdx && s.id === id);
        if (dupe) { showToast(`阶段 id '${id}' 已存在`, 'error'); return; }
        _sopDraft.stages[_sopEditingIdx] = newStage;
    } else {
        if (_sopDraft.stages.some(s => s.id === id)) {
            showToast(`阶段 id '${id}' 已存在`, 'error');
            return;
        }
        _sopDraft.stages.push(newStage);
    }

    closeModal('sopStageModal');
    loadSOPFlow();
}

async function saveSOPConfig() {
    if (!_sopDraft) return;
    if (!confirm(`保存 SOP 配置并热重载？\n\n当前备份机制会自动留旧版 yaml 到 sop/backups/。\n共 ${_sopDraft.stages.length} 个阶段。`)) return;
    try {
        const res = await api('/sop/config', { method: 'PUT', body: _sopDraft });
        showToast(`SOP 已保存并重载（备份: ${res.backup}）`, 'success');
        _sopEditMode = false;
        _sopDraft = null;
        _updateSOPButtons();
        loadSOPFlow();
    } catch (e) {
        // 显示校验错误（后端 400 时 body 有 errors 数组）
        let msg = e.message;
        try {
            const parsed = JSON.parse(e.message.replace(/^\d+\s*/, ''));
            if (parsed.errors) msg = '校验失败:\n' + parsed.errors.join('\n');
        } catch {}
        showToast(`保存失败: ${msg}`, 'error');
    }
}

// ==================== 环境管理（v0.19.x 合并到「交付 & 环境」页） ====================
// loadEnvironments / deployEnv / stopEnv 的实现迁移到 loadDeliveryPage，
// 此处留 alias 见下方（在 loadDeliveryPage 定义后）

async function deployEnv(envName) {
    if (!projectState.currentProjectId) return;
    showToast(`正在部署 ${envName} 环境...`, 'info');
    try {
        // v0.19.x: 新走 strategy-driven 端点；若 404（老后端）降级到老端点
        let res;
        try {
            res = await api(`/projects/${projectState.currentProjectId}/ci/environments/${envName}/deploy`, { method: 'POST', body: {} });
        } catch (e1) {
            // 降级
            res = await api(`/projects/${projectState.currentProjectId}/environments/${envName}/deploy`, { method: 'POST' });
        }
        showToast(`${envName} 环境已部署${res.url ? ': ' + res.url : ''}`, 'success');
        loadDeliveryPage();
    } catch (e) {
        showToast(`${envName} 部署失败: ${e.message}`, 'error');
    }
}

async function launchUEEditor() {
    if (!projectState.currentProjectId) return;
    try {
        showToast('正在启动 UE Editor…', 'info');
        const r = await api(`/projects/${projectState.currentProjectId}/ue-framework/editor-launch`, { method: 'POST' });
        showToast(r.hint || 'UE Editor 启动中', 'success');
        // 15 秒后刷新环境状态（等 Editor 加载完）
        setTimeout(() => loadDeliveryPage(), 15000);
    } catch (e) {
        showToast(`启动失败: ${e.message}`, 'error');
    }
}

async function stopEnv(envName) {
    if (!projectState.currentProjectId) return;
    try {
        try {
            await api(`/projects/${projectState.currentProjectId}/ci/environments/${envName}/stop`, { method: 'POST' });
        } catch (e1) {
            // 降级老端点
            await api(`/projects/${projectState.currentProjectId}/environments/${envName}/stop`, { method: 'POST' });
        }
        showToast(`${envName} 环境已停止`, 'info');
        loadDeliveryPage();
    } catch (e) {
        showToast(`停止失败: ${e.message}`, 'error');
    }
}

/** 刷新仓库状态 */
async function refreshRepoStatus() {
    if (!projectState.currentProjectId) return;
    try {
        // 尝试获取 git log 和 tree
        const [logData, treeData] = await Promise.allSettled([
            api(`/projects/${projectState.currentProjectId}/git/log?limit=1`),
            api(`/projects/${projectState.currentProjectId}/git/tree`),
        ]);

        // 仓库状态
        const statusEl = document.getElementById('repoStatusValue');
        if (logData.status === 'fulfilled') {
            statusEl.textContent = '✅ 已初始化';
            statusEl.style.color = 'var(--success)';
        } else {
            statusEl.textContent = '❌ 未初始化';
            statusEl.style.color = 'var(--danger, var(--ads-c-ef4444))';
        }

        // 最近提交
        const commitEl = document.getElementById('repoLastCommit');
        if (logData.status === 'fulfilled' && logData.value?.commits?.length) {
            const c = logData.value.commits[0];
            commitEl.textContent = `${c.message || '-'} (${formatDateTime(c.date)})`;
        } else {
            commitEl.textContent = '无提交记录';
        }

        // 文件数量
        const fileCountEl = document.getElementById('repoFileCount');
        if (treeData.status === 'fulfilled' && treeData.value?.tree) {
            const countFiles = (tree) => {
                let count = 0;
                for (const item of tree) {
                    if (item.type === 'file') count++;
                    else if (item.children) count += countFiles(item.children);
                }
                return count;
            };
            fileCountEl.textContent = countFiles(treeData.value.tree) + ' 个文件';
        } else {
            fileCountEl.textContent = '-';
        }
    } catch (e) {
        console.warn('刷新仓库状态失败:', e);
    }
}

/** 保存项目基本设置 */
async function saveProjectSettings() {
    if (!projectState.currentProjectId) return;
    const name = document.getElementById('settingsProjectName').value.trim();
    const description = document.getElementById('settingsProjectDesc').value.trim();
    const tech_stack = document.getElementById('settingsTechStack').value.trim();
    const status = document.getElementById('settingsProjectStatus').value;
    const git_workflow = document.getElementById('settingsGitWorkflow').value;
    const git_auto_push = git_workflow !== 'manual' && document.getElementById('settingsGitAutoPush').checked;

    if (!name) {
        showToast('项目名称不能为空', 'error');
        return;
    }

    try {
        await api(`/projects/${projectState.currentProjectId}`, { method: 'PUT', body: { name, description, tech_stack, status } });
        await api(`/projects/${projectState.currentProjectId}/git-policy`, { method: 'PATCH', body: { git_workflow, git_auto_push } });
        showToast('项目设置已保存', 'success');
        // 刷新当前项目数据
        const data = await api(`/projects/${projectState.currentProjectId}`);
        projectState.currentProject = data;
        document.getElementById('sidebarProjectName').textContent = data.name;
    } catch (e) {
        showToast(`保存失败: ${e.message}`, 'error');
    }
}

/** 保存仓库设置 */
async function saveRepoSettings() {
    if (!projectState.currentProjectId) return;
    const git_remote_url = document.getElementById('settingsGitRemote').value.trim();

    try {
        await api(`/projects/${projectState.currentProjectId}`, { method: 'PUT', body: { git_remote_url } });
        showToast('仓库配置已保存', 'success');
        const data = await api(`/projects/${projectState.currentProjectId}`);
        projectState.currentProject = data;
    } catch (e) {
        showToast(`保存失败: ${e.message}`, 'error');
    }
}

/** 本地仓库路径修改流程 */
function startEditRepoPath() {
    document.getElementById('repoPathEditArea').style.display = 'block';
    document.getElementById('btnEditRepoPath').style.display = 'none';
    const current = document.getElementById('settingsRepoPath').value;
    document.getElementById('settingsRepoPathNew').value = (current && current !== '默认路径') ? current : '';
    document.getElementById('settingsRepoPathNew').focus();
    document.getElementById('repoPathHint').textContent = '';
    document.getElementById('repoPathHint').style.color = '';
}

function cancelEditRepoPath() {
    document.getElementById('repoPathEditArea').style.display = 'none';
    document.getElementById('btnEditRepoPath').style.display = '';
}

async function saveRepoPath() {
    const newPath = document.getElementById('settingsRepoPathNew').value.trim();
    if (!newPath) { showToast('路径不能为空', 'error'); return; }

    const current = document.getElementById('settingsRepoPath').value;
    if (newPath === current) { cancelEditRepoPath(); return; }

    if (!confirm(`确认将本地仓库路径修改为：\n${newPath}\n\nAI 将从新路径读写代码，请确保路径正确。`)) return;

    const hint = document.getElementById('repoPathHint');
    hint.textContent = '验证中...';
    hint.style.color = '';

    try {
        const data = await api(`/projects/${projectState.currentProjectId}/repo-path`, {
            method: 'PUT',
            body: { repo_path: newPath }
        });
        projectState.currentProject = data;
        document.getElementById('settingsRepoPath').value = data.git_repo_path || newPath;
        cancelEditRepoPath();
        _renderWorkingPaths(data);
        if (data.warning) {
            showToast(`路径已保存（⚠️ ${data.warning}）`, 'warning');
        } else {
            showToast('本地路径已更新', 'success');
        }
    } catch (e) {
        hint.textContent = `❌ ${e.message}`;
        hint.style.color = 'var(--danger)';
    }
}

/** 在浏览器中打开 Git 远程仓库 */
function openGitRemoteUrl() {
    const url = document.getElementById('settingsGitRemote')?.value;
    if (url) {
        window.open(url.replace(/\.git$/, ''), '_blank');
    } else {
        showToast('未配置远程仓库 URL', 'warning');
    }
}

/** 复制文本到剪贴板 */
async function copyToClipboard(text) {
    if (!text) return;
    try {
        await navigator.clipboard.writeText(text);
        showToast('已复制到剪贴板', 'success');
    } catch {
        // fallback
        const ta = document.createElement('textarea');
        ta.value = text;
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        document.body.removeChild(ta);
        showToast('已复制到剪贴板', 'success');
    }
}

/** 归档项目 */
async function archiveProject() {
    if (!projectState.currentProjectId) return;
    if (!confirm('确定要归档此项目吗？归档后将不再接受新需求。')) return;
    try {
        await api(`/projects/${projectState.currentProjectId}`, { method: 'PUT', body: { status: 'archived' } });
        showToast('项目已归档', 'success');
        showProjectList();
    } catch (e) {
        showToast(`归档失败: ${e.message}`, 'error');
    }
}

/** 删除项目 */
async function deleteProject() {
    if (!projectState.currentProjectId) return;
    const name = projectState.currentProject?.name || projectState.currentProjectId;
    const input = prompt(`此操作不可恢复！\n请输入项目名称 "${name}" 确认删除：`);
    if (input !== name) {
        if (input !== null) showToast('项目名称不匹配，已取消', 'warning');
        return;
    }
    try {
        await api(`/projects/${projectState.currentProjectId}`, { method: 'DELETE' });
        showToast('项目已删除', 'success');
        showProjectList();
    } catch (e) {
        showToast(`删除失败: ${e.message}`, 'error');
    }
}

export {
    _syncNavGroupForTab,
    addProjectTrait,
    addRemote,
    applyPresetToTraits,
    archiveProject,
    cancelEditRepoPath,
    copyToClipboard,
    deleteProject,
    deployEnv,
    discardSOPChanges,
    launchUEEditor,
    loadProjectTraitsEditor,
    loadProjectUEConfig,
    loadSOPFlow,
    loadSettingsGeneral,
    loadSettingsRepo,
    loadTraitsView,
    openStageEditorNew,
    refreshRepoStatus,
    reloadSOP,
    runTraitMatch,
    saveProjectSettings,
    saveProjectTraits,
    saveProjectUEConfig,
    saveRepoPath,
    saveSOPConfig,
    saveStageFromModal,
    startEditRepoPath,
    stopEnv,
    toggleAddRemote,
    toggleNavGroup,
    toggleSOPEditMode,
};
