import { showToast } from './agents.js';
import { api } from './api.js';
import { openKnowledgeDocViewer } from './chat-files.js';
import { createRenderActions } from './dom/list-controls.js';
import { escHtml, escapeHtml } from './dom/text.js';
import { loadProjectSkills } from './extension-search.js';
import { loadTraitsView, runTraitMatch } from './project-settings.js';
import { projectState } from './state.js';

// ==================== UI 主题（仅配色，不改布局 / 内容） ====================
const ADS_THEME_KEY = 'ads_theme';
const ADS_THEMES = ['normal', 'light', 'dark'];

function getTheme() {
    return document.documentElement.getAttribute('data-theme') || 'normal';
}

function getMermaidTheme() {
    return getTheme() === 'light' ? 'default' : 'dark';
}

function setTheme(name) {
    if (!ADS_THEMES.includes(name)) return;
    const root = document.documentElement;
    // Normal 不设置属性，回落 :root 原始配色 —— 保证现有视觉零改动
    if (name === 'normal') root.removeAttribute('data-theme');
    else root.setAttribute('data-theme', name);
    try { localStorage.setItem(ADS_THEME_KEY, name); } catch (e) {}

    document.querySelectorAll('#themeSelectWrap [data-theme-value]').forEach(btn => {
        btn.classList.toggle('btn-primary', btn.dataset.themeValue === name);
    });
    refreshMermaidTheme();
}

// 已渲染的 mermaid 图随主题重绘（仅配色，失败不影响主题切换）
async function refreshMermaidTheme() {
    if (!window.mermaid) return;
    try {
        window.mermaid.initialize({
            startOnLoad: false,
            theme: getMermaidTheme(),
            securityLevel: 'strict',
            fontFamily: 'Segoe UI, PingFang SC, Microsoft YaHei, sans-serif',
        });
        const nodes = [...document.querySelectorAll('.mermaid[data-mermaid-source]')];
        nodes.forEach(el => {
            el.removeAttribute('data-processed');
            el.textContent = el.dataset.mermaidSource || '';
        });
        const live = nodes.filter(el => el.isConnected);
        if (live.length) await window.mermaid.run({ nodes: live });
    } catch (e) {
        console.warn('切换 mermaid 主题失败:', e);
    }
}

// ==================== 系统设置 Modal（v0.17：取代「全局知识库」按钮） ====================
/**
 * 项目列表页的「系统设置」按钮入口。
 * 承载所有**系统级**配置（跟具体项目无关）：
 *   - 全局知识库（原独立按钮，现集成进来）
 *   - Traits 配置（trait_taxonomy + presets + 匹配测试，v0.17）
 * 未来还可加：全局 MCP 启用开关、LLM 配置、全局环境变量等。
 */
async function showSystemSettingsModal(initialTab = 'knowledge') {
    const controls = createRenderActions();
    const modalId = 'systemSettingsModal';
    let modal = document.getElementById(modalId);
    if (modal) modal.remove();

    modal = document.createElement('div');
    modal.id = modalId;
    modal.className = 'modal-overlay active';
    controls.mount(modal, `
        <div class="modal modal-lg" style="max-width: 960px;">
            <div class="modal-header">
                <h3>⚙️ 系统设置</h3>
                <button class="btn-icon" ${controls.click(() => document.getElementById(modalId).remove())}>&times;</button>
            </div>
            <div class="modal-body" style="padding:0; display:flex; flex-direction:column; max-height:80vh;">
                <div class="inner-tabs" style="margin:16px 20px 0; flex-shrink:0;">
                    <button class="inner-tab" data-sys-tab="general" ${controls.click(() => switchSysSettingsTab('general'))}>
                        ⚙️ 通用
                    </button>
                    <button class="inner-tab" data-sys-tab="knowledge" ${controls.click(() => switchSysSettingsTab('knowledge'))}>
                        📚 全局知识库
                    </button>
                    <button class="inner-tab" data-sys-tab="skills" ${controls.click(() => switchSysSettingsTab('skills'))}>
                        🎓 Skills
                    </button>
                    <button class="inner-tab" data-sys-tab="traits" ${controls.click(() => switchSysSettingsTab('traits'))}>
                        🏷 Traits 配置
                    </button>
                </div>
                <div style="flex:1; overflow-y:auto; padding:16px 20px;">
                    <!-- 通用设置 panel -->
                    <div class="sys-settings-panel" id="sys-panel-general" style="display:none;">
                        <div class="sys-setting-group">
                            <h4 class="sys-setting-group-title">📁 项目目录</h4>
                            <div class="sys-setting-row">
                                <label class="sys-setting-label">
                                    默认本地路径
                                    <span class="sys-setting-hint">新建项目时自动放到此目录下（按项目名创建子文件夹）</span>
                                </label>
                                <div class="sys-setting-ctrl">
                                    <input type="text" id="sysDefaultProjectsDir" class="sys-setting-input"
                                           placeholder="如 F:\\ADS_Projects">
                                </div>
                            </div>
                            <div class="sys-setting-row">
                                <label class="sys-setting-label">
                                    GitHub 默认组织
                                    <span class="sys-setting-hint">create_github_repo 时的默认 org</span>
                                </label>
                                <div class="sys-setting-ctrl">
                                    <input type="text" id="sysGithubDefaultOrg" class="sys-setting-input"
                                           placeholder="如 AiDS-Projects">
                                </div>
                            </div>
                            <div style="margin-top:12px;">
                                <button class="btn btn-primary btn-sm" ${controls.click(() => saveGeneralSettings())}>保存</button>
                                <span id="sysGeneralSaveStatus" style="margin-left:8px;font-size:12px;color:var(--success);"></span>
                            </div>
                        </div>
                        <div class="sys-setting-group">
                            <h4 class="sys-setting-group-title">🎨 界面主题</h4>
                            <div class="sys-setting-row">
                                <label class="sys-setting-label">
                                    配色方案
                                    <span class="sys-setting-hint">仅改变界面配色，不影响布局与内容；切换后立即生效并记住选择</span>
                                </label>
                                <div class="sys-setting-ctrl" id="themeSelectWrap" style="display:flex;gap:8px;flex-wrap:wrap;">
                                    <button type="button" class="btn btn-sm" data-theme-value="normal" ${controls.click(() => setTheme('normal'))}>Normal 经典</button>
                                    <button type="button" class="btn btn-sm" data-theme-value="light" ${controls.click(() => setTheme('light'))}>Light 浅色</button>
                                    <button type="button" class="btn btn-sm" data-theme-value="dark" ${controls.click(() => setTheme('dark'))}>Dark 深色（默认）</button>
                                </div>
                            </div>
                        </div>
                    </div>

                    <!-- 全局知识库 panel -->
                    <div class="sys-settings-panel" id="sys-panel-knowledge">
                        <!-- 系统文档（只读） -->
                        <div style="margin-bottom:16px;">
                            <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:6px;">
                                <span style="font-size:13px;font-weight:600;">🗂 系统知识库</span>
                                <span style="font-size:11px;color:var(--text-muted);">只读 · 自动索引</span>
                            </div>
                            <div id="sysDocsModalList"><div class="empty-state-sm" style="font-size:12px;">加载中...</div></div>
                        </div>
                        <!-- 用户自定义全局文档 -->
                        <div>
                            <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:6px;">
                                <span style="font-size:13px;font-weight:600;">🌐 自定义全局文档</span>
                                <button class="btn btn-primary btn-sm" ${controls.click(() => showKnowledgeEditor('global', null))}>+ 新建文档</button>
                            </div>
                            <p style="font-size:12px;color:var(--text-muted);margin-bottom:8px;">所有项目共享，适合放编码规范、技术栈说明、安全规则等。（上限 2000 字符/次注入）</p>
                            <div id="globalKnowledgeModalList"><div class="empty-state-sm">加载中...</div></div>
                        </div>
                    </div>

                    <!-- Skills 全局配置 panel -->
                    <div class="sys-settings-panel" id="sys-panel-skills" style="display:none;">
                        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:12px;">
                            <div>
                                <span style="font-size:14px;font-weight:600;">🎓 全局 Skills 配置</span>
                                <p style="font-size:12px;color:var(--text-muted);margin:2px 0 0;">
                                    设置各 Skill 的全局默认开关。项目可在「项目 Settings → Skills」中进一步覆盖。
                                </p>
                            </div>
                            <div style="display:flex;gap:8px;">
                                <button class="btn btn-sm btn-primary" ${controls.click(() => showSkillMarketplace())}>🛒 市场</button>
                                <button class="btn btn-sm btn-ghost" ${controls.click(() => loadGlobalSkills())}>🔄 刷新</button>
                            </div>
                        </div>
                        <!-- 内置 Skills -->
                        <div style="margin-bottom:6px;font-size:12px;font-weight:600;color:var(--text-muted);text-transform:uppercase;letter-spacing:.5px;">内置 Skills</div>
                        <div id="globalSkillsBuiltin" style="margin-bottom:16px;"><div class="empty-state-sm">加载中...</div></div>
                        <!-- 已安装 Marketplace Skills -->
                        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:6px;">
                            <span style="font-size:12px;font-weight:600;color:var(--text-muted);text-transform:uppercase;letter-spacing:.5px;">已安装 Marketplace Skills</span>
                        </div>
                        <div id="globalSkillsMarketplace"><div class="empty-state-sm">暂未安装任何 Marketplace Skill，点击「🛒 市场」浏览安装</div></div>
                    </div>

                    <!-- Traits panel -->
                    <div class="sys-settings-panel" id="sys-panel-traits" style="display:none;">
                        <p style="font-size:13px;color:var(--text-muted);margin-bottom:12px;">
                            <strong>v0.17 Trait-First 架构的固定词表</strong>，新建项目时 LLM 从此处选择 trait 组装项目特征。
                            配置在 <code>backend/skills/rules/trait_taxonomy.yaml</code> 和 <code>presets.yaml</code>。只读。
                        </p>
                        <div class="settings-card">
                            <div style="display:flex; align-items:center; justify-content:space-between; margin-bottom:10px;">
                                <h3 class="settings-card-title" style="margin:0;">🏷 Trait Taxonomy</h3>
                                <button class="btn btn-sm btn-ghost" ${controls.click(() => loadTraitsView())}>🔄 刷新</button>
                            </div>
                            <div id="traitsTaxonomyList"><div class="empty-state-sm">加载中...</div></div>
                        </div>
                        <div class="settings-card" style="margin-top:16px;">
                            <h3 class="settings-card-title">📦 内置 Presets</h3>
                            <p class="settings-description" style="margin:6px 0 10px;">
                                命名的 trait 组合快捷方式。对话中 LLM 会用关键词评分算法推荐匹配的 preset。
                            </p>
                            <div id="traitsPresetsList"><div class="empty-state-sm">加载中...</div></div>
                        </div>
                        <div class="settings-card" style="margin-top:16px;">
                            <h3 class="settings-card-title">🧪 Preset 匹配测试</h3>
                            <p class="settings-description" style="margin:6px 0 10px;">
                                输入一段用户可能说的话，看 LLM 会被推荐哪个 preset。跟对话里真实触发的是同一个匹配器。
                            </p>
                            <div style="display:flex; gap:8px; margin-bottom:12px;">
                                <input type="text" id="traitsMatchInput" class="form-control" style="flex:1;" placeholder="例：帮我做个 UE5 平台跳跃游戏">
                                <button class="btn btn-primary btn-sm" ${controls.click(() => runTraitMatch())}>试一下</button>
                            </div>
                            <div id="traitsMatchResult"></div>
                        </div>
                    </div>
                </div>
            </div>
            <div class="modal-footer">
                <button class="btn btn-secondary" ${controls.click(() => document.getElementById(modalId).remove())}>关闭</button>
            </div>
        </div>
    `);
    document.body.appendChild(modal);
    switchSysSettingsTab(initialTab);
}

function switchSysSettingsTab(tab) {
    document.querySelectorAll('#systemSettingsModal [data-sys-tab]').forEach(btn => {
        btn.classList.toggle('active', btn.dataset.sysTab === tab);
    });
    document.querySelectorAll('.sys-settings-panel').forEach(p => {
        p.style.display = p.id === `sys-panel-${tab}` ? 'block' : 'none';
    });
    // 懒加载对应 tab 的数据
    if (tab === 'knowledge') _loadGlobalKnowledgeIntoModal();
    if (tab === 'traits') loadTraitsView();
    if (tab === 'skills') loadGlobalSkills();
    if (tab === 'general') loadGeneralSettings();
}

async function loadGeneralSettings() {
    // 主题选中态来自 localStorage，不依赖后端接口
    document.querySelectorAll('#themeSelectWrap [data-theme-value]').forEach(btn => {
        btn.classList.toggle('btn-primary', btn.dataset.themeValue === getTheme());
    });
    try {
        const data = await api('/system/settings');
        const s = data.settings || {};
        const dirEl = document.getElementById('sysDefaultProjectsDir');
        const orgEl = document.getElementById('sysGithubDefaultOrg');
        if (dirEl) dirEl.value = s.projects_default_dir || '';
        if (orgEl) orgEl.value = s.github_default_org || '';
    } catch (e) {
        console.warn('加载通用设置失败:', e);
    }
}

async function saveGeneralSettings() {
    const dirEl = document.getElementById('sysDefaultProjectsDir');
    const orgEl = document.getElementById('sysGithubDefaultOrg');
    const statusEl = document.getElementById('sysGeneralSaveStatus');
    try {
        await api('/system/settings', {
            method: 'POST',
            body: {
                settings: {
                    projects_default_dir: dirEl?.value?.trim() || '',
                    github_default_org:   orgEl?.value?.trim() || '',
                }
            }
        });
        if (statusEl) {
            statusEl.textContent = '✓ 已保存';
            setTimeout(() => { if (statusEl) statusEl.textContent = ''; }, 2000);
        }
    } catch (e) {
        if (statusEl) statusEl.textContent = '保存失败: ' + e.message;
    }
}

// ==================== 全局 Skills 管理 ====================

async function loadGlobalSkills() {
    const controls = createRenderActions();
    const builtinEl = document.getElementById('globalSkillsBuiltin');
    const marketEl  = document.getElementById('globalSkillsMarketplace');
    if (!builtinEl) return;

    try {
        const data = await api('/skills');
        const skills = data.skills || [];
        const builtin    = skills.filter(s => s.source !== 'marketplace');
        const marketplace = skills.filter(s => s.source === 'marketplace');

        const renderRow = (sk) => {
            const traits = sk.traits_match && Object.keys(sk.traits_match).length
                ? `<span style="font-size:10px;color:var(--text-muted);margin-left:6px;">${JSON.stringify(sk.traits_match)}</span>`
                : '';
            const overrideBadge = sk.overridden
                ? `<span style="font-size:10px;padding:1px 5px;border-radius:3px;background:rgba(99,102,241,.15);color:var(--ads-c-818cf8);margin-left:6px;">已覆盖</span>`
                : '';
            const resetBtn = sk.overridden
                ? `<button class="btn btn-xs btn-ghost" ${controls.click(() => resetGlobalSkill(sk.id))} title="恢复 skills.json 默认值" style="font-size:11px;padding:2px 6px;">↩ 重置</button>`
                : '';
            return `<div class="skill-row" style="display:flex;align-items:center;gap:8px;padding:7px 10px;border-bottom:1px solid var(--border);font-size:13px;">
                <label class="toggle-switch" style="flex-shrink:0;">
                    <input type="checkbox" ${sk.enabled ? 'checked' : ''} ${controls.change((_event, node) => toggleGlobalSkill(sk.id, node.checked))}>
                    <span class="toggle-slider"></span>
                </label>
                <div style="flex:1;min-width:0;">
                    <div style="display:flex;align-items:center;flex-wrap:wrap;gap:4px;">
                        <span style="font-weight:500;">${escapeHtml(sk.name)}</span>
                        ${overrideBadge}${traits}
                    </div>
                    <div style="font-size:11px;color:var(--text-muted);margin-top:1px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(sk.description || '')}</div>
                </div>
                <div style="flex-shrink:0;font-size:11px;color:var(--text-muted);">${(sk.inject_to || []).join(', ')}</div>
                ${resetBtn}
            </div>`;
        };

        controls.mount(builtinEl, builtin.length
            ? builtin.map(renderRow).join('')
            : '<div class="empty-state-sm">暂无内置 Skill</div>');

        if (marketEl) {
            // 已安装的 marketplace skill：显示 Toggle + 卸载按钮
            const renderMarketRow = (sk) => {
                const overrideBadge = sk.overridden
                    ? `<span style="font-size:10px;padding:1px 5px;border-radius:3px;background:rgba(99,102,241,.15);color:var(--ads-c-818cf8);margin-left:6px;">已覆盖</span>`
                    : '';
                const resetBtn = sk.overridden
                    ? `<button class="btn btn-xs btn-ghost" ${controls.click(() => resetGlobalSkill(sk.id))} style="font-size:11px;padding:2px 6px;">↩</button>`
                    : '';
                return `<div class="skill-row" style="display:flex;align-items:center;gap:8px;padding:7px 10px;border-bottom:1px solid var(--border);font-size:13px;">
                    <label class="toggle-switch" style="flex-shrink:0;">
                        <input type="checkbox" ${sk.enabled ? 'checked' : ''} ${controls.change((_event, node) => toggleGlobalSkill(sk.id, node.checked))}>
                        <span class="toggle-slider"></span>
                    </label>
                    <div style="flex:1;min-width:0;">
                        <div style="display:flex;align-items:center;gap:4px;">
                            <span style="font-weight:500;">${escapeHtml(sk.name)}</span>
                            ${overrideBadge}
                        </div>
                        <div style="font-size:11px;color:var(--text-muted);margin-top:1px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(sk.description || '')}</div>
                    </div>
                    ${resetBtn}
                    <button class="btn btn-xs btn-ghost" ${controls.click(() => uninstallMarketplaceSkill(sk.id))} title="从系统移除" style="font-size:11px;padding:2px 6px;color:var(--danger);">移除</button>
                </div>`;
            };
            controls.mount(marketEl, marketplace.length
                ? marketplace.map(renderMarketRow).join('')
                : '<div class="empty-state-sm" style="font-size:12px;">暂未安装任何 Marketplace Skill，点击「🛒 市场」浏览安装</div>');
        }
    } catch (e) {
        if (builtinEl) builtinEl.innerHTML = `<div class="empty-state-sm" style="color:var(--danger)">加载失败: ${e.message}</div>`;
    }
}

async function toggleGlobalSkill(skillId, enabled) {
    try {
        await api(`/skills/${encodeURIComponent(skillId)}/${enabled ? 'enable' : 'disable'}`, { method: 'POST' });
        showToast(`${enabled ? '已全局开启' : '已全局关闭'} Skill: ${skillId}`, 'success');
        loadGlobalSkills();
    } catch (e) {
        showToast(`操作失败: ${e.message}`, 'error');
        loadGlobalSkills(); // 回滚 UI
    }
}

async function resetGlobalSkill(skillId) {
    try {
        await api(`/skills/${encodeURIComponent(skillId)}/override`, { method: 'DELETE' });
        showToast(`已重置为 skills.json 默认值`, 'success');
        loadGlobalSkills();
    } catch (e) {
        showToast(`重置失败: ${e.message}`, 'error');
    }
}

// ==================== Skill 市场（全页面版）====================

let _marketplaceAllSkills = [];
let _marketplaceScope = 'system';
let _marketplaceActiveCategory = '全部';
let _marketplaceActiveTag = '';   // 空字符串 = 不按 Tag 过滤

// Tag（细粒度分类）→ 大分类 映射（全量覆盖所有已知 Tag）
const _MKT_CATEGORY_MAP = {
    // 金融投资
    'a-share-analysis':'金融投资','equity-research':'金融投资','finance':'金融投资',
    'finance-data':'金融投资','financial-analysis':'金融投资','investment-banking':'金融投资',
    'private-equity':'金融投资','wealth-management':'金融投资','trading-agent':'金融投资',
    'ai-hedge-fund':'金融投资','lseg':'金融投资','spglobal':'金融投资',
    // 开发工具
    'design-to-code':'开发工具','modern-webapp':'开发工具','webapp-testing':'开发工具',
    'dockerfile-gen':'开发工具','agent-sdk-dev':'开发工具','cloudbase':'开发工具',
    'codebuddy-chat-web':'开发工具','codebuddy-md-management':'开发工具',
    'ardot-design-generator':'开发工具','plugin-dev':'开发工具','testbuddy':'开发工具',
    'playwright-cli':'开发工具','hookify':'开发工具','security-rules':'开发工具',
    'skills-security-check':'开发工具','tmap-lbs-plugin':'开发工具','agent-browser':'开发工具',
    // 数据分析
    'data':'数据分析','data-analysis':'数据分析','deep-research':'数据分析',
    // 游戏
    'godot-mcp':'游戏',
    // 内容创作
    'document-skills':'内容创作','ppt-implement':'内容创作','ppt-writer':'内容创作',
    'internal-comms':'内容创作','executing-marketing-campaigns':'内容创作',
    'remotion-video-generator':'内容创作','tencent-docs':'内容创作','pdf':'内容创作',
    // 效率提升
    'product-management':'效率提升','magicai-hub':'效率提升',
    'lexiang-knowledge-plugins':'效率提升',
    // AI智能
    'general-skills':'AI智能','hot-skills':'AI智能','oh-my-codebuddy':'AI智能',
    'codebuddy-plugins-official':'AI智能','cb_teams_marketplace':'AI智能',
    'find-skills':'AI智能','skill-creator':'AI智能','plugin-finder':'AI智能',
};
const _MKT_BROAD_CATS = ['全部','AI智能','金融投资','开发工具','数据分析','内容创作','效率提升','游戏','通用'];

function _getBroadCategory(tag) {
    return _MKT_CATEGORY_MAP[tag] || '通用';
}

function showSkillMarketplace() { _openSkillMarketplace('system'); }
function showProjectSkillMarketplace() {
    if (!projectState.currentProjectId) { showToast('请先进入项目', 'error'); return; }
    _openSkillMarketplace('project');
}

async function _openSkillMarketplace(scope) {
    const controls = createRenderActions();
    _marketplaceScope = scope;
    _marketplaceActiveCategory = '全部';
    _marketplaceActiveTag = '';

    const pageId = 'skillMarketplacePage';
    let page = document.getElementById(pageId);
    if (page) { page.remove(); return; }

    page = document.createElement('div');
    page.id = pageId;
    page.style.cssText = 'position:fixed;top:0;left:0;width:100%;height:100%;z-index:10000;background:var(--bg);display:flex;flex-direction:column;overflow:hidden;';
    controls.mount(page, `
        <div style="display:flex;align-items:center;justify-content:space-between;padding:16px 32px;border-bottom:1px solid var(--border);flex-shrink:0;">
            <div>
                <h2 style="margin:0;font-size:20px;">🛒 Skill 市场</h2>
                <p id="mkt-subtitle" style="margin:2px 0 0;font-size:12px;color:var(--text-muted);">加载中...</p>
            </div>
            <button class="btn-icon" ${controls.click(() => document.getElementById('skillMarketplacePage').remove())} style="font-size:20px;">&times;</button>
        </div>
        <!-- 大分类（7-8 个） -->
        <div id="mkt-categories" style="display:flex;gap:8px;padding:10px 32px;border-bottom:1px solid var(--border);flex-shrink:0;overflow-x:auto;white-space:nowrap;">
            <div class="empty-state-sm" style="font-size:12px;">加载中...</div>
        </div>
        <!-- Tag 行（细粒度，可点击过滤） -->
        <div id="mkt-tags" style="display:flex;flex-wrap:wrap;gap:6px;padding:8px 32px 10px;border-bottom:1px solid var(--border);flex-shrink:0;min-height:38px;"></div>
        <!-- 搜索框 -->
        <div style="padding:10px 32px;flex-shrink:0;">
            <div style="position:relative;max-width:600px;">
                <svg style="position:absolute;left:10px;top:50%;transform:translateY(-50%);color:var(--text-muted);" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>
                <input id="mkt-search" type="text" placeholder="搜索 Skill 名称或描述..."
                    ${controls.bind({input: _filterMarketplace})}
                    style="width:100%;padding:7px 12px 7px 32px;border:1px solid var(--border);border-radius:8px;background:var(--bg-elevated);color:var(--text);font-size:13px;box-sizing:border-box;">
            </div>
        </div>
        <!-- Skill 列表 -->
        <div id="mkt-list" style="flex:1;overflow-y:auto;padding:0 32px 24px;"></div>`);
    document.body.appendChild(page);

    // 加载数据，并用已安装列表做兜底校正
    try {
        const url = scope === 'project'
            ? `/projects/${projectState.currentProjectId}/skills/marketplace`
            : '/skills/marketplace';
        const data = await api(url);
        _marketplaceAllSkills = data.skills || [];

        // 兜底：再拉一次已安装列表，补正 installed 字段
        try {
            const installedUrl = scope === 'project'
                ? `/projects/${projectState.currentProjectId}/skills`
                : '/skills';
            const installedData = await api(installedUrl);
            const installedSkills = scope === 'project'
                ? (installedData.skills || []).filter(s => s.source === 'custom' || s.source === 'global')
                : (installedData.skills || []);
            // use_skills 目录下的条目在全局列表里 source='marketplace' 或通过 id 匹配
            const installedIds = new Set(
                (installedData.skills || []).map(s => s.id)
            );
            // 同时，系统级已安装 = use_skills/ 里的（dir_name 和 skill id 相同）
            _marketplaceAllSkills.forEach(sk => {
                if (installedIds.has(sk.dir_name)) sk.installed = true;
            });
        } catch (_) { /* 兜底失败不影响主流程 */ }

        _renderMarketplace();
    } catch (e) {
        document.getElementById('mkt-list').innerHTML =
            `<div class="empty-state-sm" style="color:var(--danger);padding:40px 0;">加载失败: ${escapeHtml(e.message)}</div>`;
    }
}

function _renderMarketplace() {
    const controls = createRenderActions();
    const allSkills = _marketplaceAllSkills;
    const search = (document.getElementById('mkt-search')?.value || '').toLowerCase();
    const broadCat = _marketplaceActiveCategory;
    const activeTag = _marketplaceActiveTag;

    // 大分类 Tab（固定 7-8 个 + 计数）
    const catEl = document.getElementById('mkt-categories');
    if (catEl) {
        controls.mount(catEl, _MKT_BROAD_CATS.map(c => {
            const cnt = c === '全部' ? allSkills.length
                : allSkills.filter(s => _getBroadCategory(s.category || '通用') === c).length;
            if (cnt === 0 && c !== '全部') return '';
            const active = c === broadCat;
            return `<button ${controls.click(() => _setMarketplaceCategory(c))}
                style="padding:5px 16px;border-radius:20px;font-size:12px;cursor:pointer;white-space:nowrap;flex-shrink:0;
                       border:1px solid ${active ? 'var(--primary)' : 'var(--border)'};
                       background:${active ? 'var(--primary)' : 'var(--bg-elevated)'};
                       color:${active ? 'var(--ads-c-fff)' : 'var(--text-muted)'};">
                ${escapeHtml(c)}<span style="margin-left:4px;opacity:.7;font-size:10px;">${cnt}</span>
            </button>`;
        }).join(''));
    }

    // Tag 行 — 当前大分类下的细粒度 Tag（按出现次数排序）
    const tagEl = document.getElementById('mkt-tags');
    if (tagEl) {
        const tagsInCat = allSkills
            .filter(s => broadCat === '全部' || _getBroadCategory(s.category || '通用') === broadCat)
            .map(s => s.category || '通用')
            .filter(Boolean);
        const tagCounts = {};
        tagsInCat.forEach(t => { tagCounts[t] = (tagCounts[t] || 0) + 1; });
        const sortedTags = Object.entries(tagCounts).sort((a, b) => b[1] - a[1]).map(e => e[0]);
        if (sortedTags.length === 0) {
            tagEl.innerHTML = '';
        } else {
            controls.mount(tagEl, sortedTags.map(t => {
                const isActive = t === activeTag;
                return `<span ${controls.click(() => _setMarketplaceTag(t))}
                    style="padding:2px 10px;border-radius:10px;font-size:11px;cursor:pointer;
                           border:1px solid ${isActive ? 'var(--primary)' : 'var(--border)'};
                           background:${isActive ? 'rgba(99,102,241,.15)' : 'transparent'};
                           color:${isActive ? 'var(--primary)' : 'var(--text-muted)'};">
                    ${escapeHtml(t)}<span style="margin-left:3px;opacity:.6;">${tagCounts[t]}</span>
                </span>`;
            }).join(''));
        }
    }

    // 三重过滤：大分类 + Tag + 搜索
    const filtered = allSkills.filter(sk => {
        const tag = sk.category || '通用';
        const broadCatMatch = broadCat === '全部' || _getBroadCategory(tag) === broadCat;
        const tagMatch = !activeTag || tag === activeTag;
        const searchMatch = !search ||
            (sk.name || '').toLowerCase().includes(search) ||
            (sk.description || '').toLowerCase().includes(search) ||
            (sk.dir_name || '').toLowerCase().includes(search);
        return broadCatMatch && tagMatch && searchMatch;
    });

    // 副标题
    const subtitle = document.getElementById('mkt-subtitle');
    if (subtitle) subtitle.textContent = `共 ${allSkills.length} 个 Skill · 显示 ${filtered.length} 个${_marketplaceScope === 'project' ? ' · 安装到项目' : ' · 安装到系统'}`;

    // 渲染列表
    const listEl = document.getElementById('mkt-list');
    if (!listEl) return;
    if (!filtered.length) {
        listEl.innerHTML = '<div class="empty-state-sm" style="padding:40px 0;">没有匹配的 Skill</div>';
        return;
    }

    const installLabel = _marketplaceScope === 'project' ? '添加到项目' : '添加到系统';
    controls.mount(listEl, filtered.map(sk => {
        const initial = (sk.name || sk.dir_name || '?')[0].toUpperCase();
        const colors = ['#6366f1','#8b5cf6','#06b6d4','#10b981','#f59e0b','#ef4444','#ec4899','#3b82f6'];
        const color = colors[(sk.dir_name || '').charCodeAt(0) % colors.length];
        const tag = sk.category || '通用';
        const tagHtml = `<span ${controls.click(() => _setMarketplaceTag(tag))} style="font-size:10px;padding:1px 7px;border-radius:10px;cursor:pointer;background:var(--bg-elevated);color:var(--text-muted);border:1px solid var(--border);" title="按此 Tag 筛选">${escapeHtml(tag)}</span>`;
        const actionBtn = sk.installed
            ? `<div style="display:flex;align-items:center;gap:6px;">
                 <span style="font-size:12px;padding:4px 12px;border-radius:6px;background:rgba(52,211,88,.12);color:var(--ads-c-34d058);border:1px solid rgba(52,211,88,.3);white-space:nowrap;font-weight:500;">✓ 已安装</span>
                 <button class="btn btn-xs btn-ghost" ${controls.click(() => _mktUninstall(sk.dir_name))} style="color:var(--text-muted);font-size:11px;" title="从系统移除">移除</button>
               </div>`
            : `<button class="btn btn-sm btn-primary" ${controls.click((_event, node) => _mktInstall(sk.dir_name, node))} style="font-size:12px;white-space:nowrap;">+ ${installLabel}</button>`;
        return `
        <div style="display:flex;align-items:center;gap:14px;padding:11px 0;border-bottom:1px solid var(--border);">
            <div style="width:36px;height:36px;border-radius:8px;background:${color}22;color:${color};display:flex;align-items:center;justify-content:center;font-weight:700;font-size:15px;flex-shrink:0;">${initial}</div>
            <div style="flex:1;min-width:0;">
                <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                    <span style="font-weight:500;font-size:13px;">${escapeHtml(sk.name || sk.dir_name)}</span>
                    ${tagHtml}
                </div>
                <div style="font-size:12px;color:var(--text-muted);margin-top:3px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml((sk.description || sk.dir_name).slice(0, 150))}</div>
            </div>
            <div style="display:flex;align-items:center;gap:8px;flex-shrink:0;">${actionBtn}</div>
        </div>`;
    }).join(''));
}

function _setMarketplaceCategory(cat) {
    _marketplaceActiveCategory = cat;
    _marketplaceActiveTag = '';  // 切换大分类时清空 Tag 筛选
    _renderMarketplace();
}

function _setMarketplaceTag(tag) {
    _marketplaceActiveTag = _marketplaceActiveTag === tag ? '' : tag;  // 再次点击取消
    _renderMarketplace();
}

function _filterMarketplace() {
    _renderMarketplace();
}

async function _mktInstall(dirName, btn) {
    if (btn) { btn.disabled = true; btn.textContent = '安装中…'; }
    try {
        if (_marketplaceScope === 'project' && projectState.currentProjectId) {
            await api(`/projects/${projectState.currentProjectId}/skills/marketplace/${encodeURIComponent(dirName)}/install`, { method: 'POST' });
            showToast(`已为项目安装 Skill: ${dirName}`, 'success');
            loadProjectSkills();
        } else {
            await api(`/skills/marketplace/${encodeURIComponent(dirName)}/install`, { method: 'POST' });
            showToast(`已安装 Skill: ${dirName}`, 'success');
            loadGlobalSkills();
        }
        // 更新本地缓存
        const sk = _marketplaceAllSkills.find(s => s.dir_name === dirName);
        if (sk) sk.installed = true;
        _renderMarketplace();
    } catch (e) {
        showToast(`安装失败: ${e.message}`, 'error');
        if (btn) { btn.disabled = false; btn.textContent = `+ ${_marketplaceScope === 'project' ? '添加到项目' : '添加到系统'}`; }
    }
}

async function _mktUninstall(dirName) {
    if (!confirm(`确认移除 Skill「${dirName}」？`)) return;
    try {
        if (_marketplaceScope === 'project' && projectState.currentProjectId) {
            await api(`/projects/${projectState.currentProjectId}/skills/use/${encodeURIComponent(dirName)}`, { method: 'DELETE' });
            loadProjectSkills();
        } else {
            await api(`/skills/use/${encodeURIComponent(dirName)}`, { method: 'DELETE' });
            loadGlobalSkills();
        }
        showToast(`已移除 Skill: ${dirName}`, 'success');
        const sk = _marketplaceAllSkills.find(s => s.dir_name === dirName);
        if (sk) sk.installed = false;
        _renderMarketplace();
    } catch (e) {
        showToast(`移除失败: ${e.message}`, 'error');
    }
}

// 兼容旧调用
async function installMarketplaceSkill(dirName, btn) { await _mktInstall(dirName, btn); }
async function uninstallMarketplaceSkill(dirName) { await _mktUninstall(dirName); }
async function installProjectMarketplaceSkill(dirName, btn) { await _mktInstall(dirName, btn); }
async function uninstallProjectMarketplaceSkill(dirName) { await _mktUninstall(dirName); }

// ==================== 知识库管理 ====================

/** 当前知识库编辑器状态 */
let _knowledgeEditorScope = null;   // 'global' | 'project'
let _knowledgeEditorFilename = null; // null = 新建

/**
 * @deprecated 已被 showSystemSettingsModal('knowledge') 取代。
 * 保留作向后兼容（旧代码引用或未来快捷键可能还用到）。
 */
function showGlobalKnowledgeModal() {
    showSystemSettingsModal('knowledge');
}

async function _loadGlobalKnowledgeIntoModal() {
    // 并行加载系统文档 + 用户自定义全局文档
    const [sysContainer, customContainer] = [
        document.getElementById('sysDocsModalList'),
        document.getElementById('globalKnowledgeModalList'),
    ];

    await Promise.all([
        // 系统知识库（只读）
        sysContainer ? (async () => {
            try {
                const data = await api('/knowledge/system');
                const docs = data.docs || [];
                if (!docs.length) {
                    sysContainer.innerHTML = '<span style="color:var(--text-muted);font-size:12px;">暂无系统文档</span>';
                    return;
                }
                const byGroup = { docs: [], devnotes: [] };
                docs.forEach(d => (byGroup[d.group] || byGroup.docs).push(d));
                const renderGroup = (title, icon, items) => !items.length ? '' : `
                    <div class="sys-doc-group">
                        <div class="sys-doc-group-title">${icon} ${title}（${items.length}）</div>
                        ${items.map(d => `
                            <div class="sys-doc-row">
                                <span class="sys-doc-name" title="${escapeHtml(d.display_name)}">${escapeHtml(d.display_name)}</span>
                                <span class="sys-doc-size">${Math.round(d.size / 1024 * 10) / 10}KB</span>
                            </div>
                        `).join('')}
                    </div>`;
                sysContainer.innerHTML =
                    renderGroup('技术方案文档', '📄', byGroup.docs) +
                    renderGroup('开发日志', '📝', byGroup.devnotes);
            } catch (e) {
                sysContainer.innerHTML = `<span style="color:var(--danger);font-size:12px;">加载失败</span>`;
            }
        })() : Promise.resolve(),

        // 用户自定义全局文档
        customContainer ? (async () => {
            try {
                const res = await api('/knowledge/global');
                renderKnowledgeDocList(customContainer, res.docs || [], 'global', null);
            } catch (e) {
                customContainer.innerHTML = `<div class="empty-state-sm">加载失败: ${escHtml(e.message)}</div>`;
            }
        })() : Promise.resolve(),
    ]);
}

/** 知识库 Tab 统一入口 */
async function loadSettingsKnowledge() {
    await Promise.all([
        loadKnowledgeIndexBrowser(),
        loadSystemDocs(),
        loadKnowledgeDocs(),
        ...(projectState.currentProjectId ? [loadKnowledgeScanPaths()] : []),
    ]);
}

// ===================== FTS 索引浏览器 =====================

let _kbIndexOffset = 0;
const _KB_INDEX_PAGE = 40;

/** 当前 FTS 列表页（供主舞台上一条/下一条） */
let _kbBrowseQueue = [];
let _kbBrowseCursor = -1;

function _syncKbBrowseQueue(items) {
    _kbBrowseQueue = (items || []).map(it => ({
        id: it.id,
        title: it.display_name || it.filename || ('#' + it.id),
        filename: it.filename || '',
    }));
    _kbBrowseCursor = -1;
}

function kbBrowseNavHtml(controls, docId) {
    const id = parseInt(docId, 10);
    if (!_kbBrowseQueue.length || !id) return '';
    const idx = _kbBrowseQueue.findIndex(x => x.id === id);
    if (idx < 0) return ''; // 当前文档不在最近一次 FTS 列表中
    _kbBrowseCursor = idx;
    if (_kbBrowseQueue.length < 2) return '';
    const at = _kbBrowseCursor + 1;
    const prevDis = _kbBrowseCursor <= 0 ? 'disabled' : '';
    const nextDis = _kbBrowseCursor >= _kbBrowseQueue.length - 1 ? 'disabled' : '';
    return `
        <span class="main-ws-badge kb-browse-pos" title="当前列表位置">${at}/${_kbBrowseQueue.length}</span>
        <button type="button" class="btn-icon main-ws-action" ${prevDis}
            title="上一条（列表）" ${controls.click(() => navigateKbBrowse(-1))}>↑</button>
        <button type="button" class="btn-icon main-ws-action" ${nextDis}
            title="下一条（列表）" ${controls.click(() => navigateKbBrowse(1))}>↓</button>`;
}

function navigateKbBrowse(delta) {
    if (!_kbBrowseQueue.length) {
        showToast('请先在知识库 FTS 列表打开文档', 'info');
        return;
    }
    const next = _kbBrowseCursor + delta;
    if (next < 0) {
        showToast('已是列表第一条', 'info');
        return;
    }
    if (next >= _kbBrowseQueue.length) {
        showToast('已是列表最后一条', 'info');
        return;
    }
    _kbBrowseCursor = next;
    const it = _kbBrowseQueue[next];
    openKnowledgeDocViewer(it.id, { title: it.title, filename: it.filename });
}

async function loadKnowledgeIndexBrowser(opts = {}) {
    const listEl = document.getElementById('kbIndexList');
    const statsEl = document.getElementById('kbIndexStats');
    const pagerEl = document.getElementById('kbIndexPager');
    if (!listEl) return;

    if (opts.resetOffset) _kbIndexOffset = 0;
    if (typeof opts.offset === 'number') _kbIndexOffset = opts.offset;

    const q = (document.getElementById('kbIndexSearch')?.value || '').trim();
    const scope = document.getElementById('kbIndexScope')?.value || 'all';
    const sortEl = document.getElementById('kbIndexSort');
    let sort = sortEl?.value || '';
    if (!sort) sort = q ? 'rank' : 'updated';
    const params = new URLSearchParams({
        scope,
        sort,
        limit: String(_KB_INDEX_PAGE),
        offset: String(_kbIndexOffset),
    });
    if (q) params.set('q', q);
    if (scope === 'project' && projectState.currentProjectId) params.set('project_id', projectState.currentProjectId);

    listEl.innerHTML = '<div class="empty-state-sm">加载中...</div>';
    try {
        const data = await api(`/knowledge/index?${params}`);
        _renderKbIndexStats(statsEl, data.stats || {});
        _renderKbIndexList(listEl, data.items || [], !!q);
        _renderKbIndexPager(pagerEl, data.total_filtered || 0, data.offset || 0, data.limit || _KB_INDEX_PAGE);
    } catch (e) {
        listEl.innerHTML = `<div class="empty-state-sm" style="color:var(--danger)">加载失败: ${escapeHtml(e.message)}</div>`;
    }
}

function _renderKbIndexStats(el, stats) {
    if (!el) return;
    const fmtSize = (n) => n >= 1024 * 1024
        ? `${(n / 1024 / 1024).toFixed(1)}MB`
        : n >= 1024 ? `${(n / 1024).toFixed(0)}KB` : `${n || 0}B`;
    el.innerHTML = `
        <div class="kb-index-stat"><span class="kb-index-stat-n">${stats.total || 0}</span><span class="kb-index-stat-l">总条目</span></div>
        <div class="kb-index-stat"><span class="kb-index-stat-n">${stats.system_count || 0}</span><span class="kb-index-stat-l">系统</span></div>
        <div class="kb-index-stat"><span class="kb-index-stat-n">${stats.global_count || 0}</span><span class="kb-index-stat-l">全局</span></div>
        <div class="kb-index-stat"><span class="kb-index-stat-n">${stats.project_count || 0}</span><span class="kb-index-stat-l">项目</span></div>
        <div class="kb-index-stat"><span class="kb-index-stat-n">${fmtSize(stats.total_chars || 0)}</span><span class="kb-index-stat-l">正文量</span></div>
        <div class="kb-index-stat"><span class="kb-index-stat-n">${stats.total_hits || 0}</span><span class="kb-index-stat-l">命中次数</span></div>
    `;
}

function _kbIndexScopeBadge(scope) {
    const map = {
        system: { label: '系统', cls: 'kb-scope-system' },
        global: { label: '全局', cls: 'kb-scope-global' },
        project: { label: '项目', cls: 'kb-scope-project' },
    };
    const m = map[scope] || { label: scope || '?', cls: '' };
    return `<span class="kb-scope-badge ${m.cls}">${m.label}</span>`;
}

function _renderKbIndexList(el, items, isSearch) {
    const controls = createRenderActions();
    if (!el) return;
    _syncKbBrowseQueue(items);
    if (!items.length) {
        el.innerHTML = `<div class="empty-state-sm">${isSearch ? '未命中任何索引条目' : '索引为空（启动后端后会自动补录 docs/ 与 dev-notes/）'}</div>`;
        return;
    }
    controls.mount(el, items.map((it, i) => {
        const sizeKb = ((it.size || 0) / 1024).toFixed(1);
        const updated = (it.updated_at || '').slice(0, 16).replace('T', ' ');
        const agent = it.agent_scope ? `<span class="kb-index-meta">scope:${escapeHtml(it.agent_scope)}</span>` : '';
        const hits = (it.used_count || 0) > 0
            ? `<span class="kb-index-meta kb-index-hits">引用 ${it.used_count}</span>` : '';
        const pid = it.project_id
            ? `<span class="kb-index-meta" title="${escapeHtml(it.project_id)}">${escapeHtml(String(it.project_id).slice(0, 12))}</span>`
            : '';
        const snippet = it.snippet
            ? `<div class="kb-index-snippet">${_formatKbSnippet(it.snippet)}</div>`
            : '';
        return `
            <div class="kb-index-row" ${controls.click(() => { _kbBrowseCursor=i; openKnowledgeDocViewer(it.id, {title:it.display_name || it.filename}); })}>
                <div class="kb-index-row-main">
                    ${_kbIndexScopeBadge(it.scope)}
                    <span class="kb-index-name" title="${escapeHtml(it.filename)}">${escapeHtml(it.display_name || it.filename)}</span>
                    <span class="kb-index-size">${sizeKb}KB</span>
                    ${agent}${hits}${pid}
                    <span class="kb-index-meta">${escapeHtml(updated)}</span>
                </div>
                ${snippet}
            </div>`;
    }).join(''));
}

function _formatKbSnippet(snippet) {
    // snippet 里用 ** 标亮，转成 <mark>
    const esc = escapeHtml(snippet || '');
    return esc.replace(/\*\*(.*?)\*\*/g, '<mark>$1</mark>');
}

function _renderKbIndexPager(el, total, offset, limit) {
    const controls = createRenderActions();
    if (!el) return;
    if (total <= limit) {
        el.innerHTML = total
            ? `<span style="color:var(--text-muted);font-size:12px;">共 ${total} 条</span>`
            : '';
        return;
    }
    const page = Math.floor(offset / limit) + 1;
    const pages = Math.ceil(total / limit);
    const prevDisabled = offset <= 0 ? 'disabled' : '';
    const nextDisabled = offset + limit >= total ? 'disabled' : '';
    controls.mount(el, `
        <button class="btn btn-xs btn-outline" ${prevDisabled}
            ${controls.click(() => loadKnowledgeIndexBrowser({offset:Math.max(0, offset - limit)}))}>上一页</button>
        <span style="font-size:12px;color:var(--text-muted);margin:0 8px;">${page} / ${pages}（共 ${total}）</span>
        <button class="btn btn-xs btn-outline" ${nextDisabled}
            ${controls.click(() => loadKnowledgeIndexBrowser({offset:offset + limit}))}>下一页</button>
    `);
}

async function previewKnowledgeIndexDoc(docId) {
    openKnowledgeDocViewer(docId);
}

/** 无项目壳层时的兜底弹窗（与主舞台同源数据） */
async function _previewKnowledgeIndexModal(docId) {
    const controls = createRenderActions();
    try {
        const data = await api(`/knowledge/index/${docId}`);
        document.getElementById('kbIndexPreviewModal')?.remove();
        const title = escapeHtml(data.display_name || data.filename || `#${docId}`);
        const bodyHtml = (window.marked && data.content)
            ? `<div class="markdown-body kb-index-preview-md">${marked.parse(data.content)}</div>`
            : `<pre class="kb-index-preview-pre">${escapeHtml(data.content || '')}</pre>`;
        const meta = [
            data.scope === 'system' ? '系统' : (data.project_id ? `项目: ${data.project_id}` : '全局'),
            `${((data.size || 0) / 1024).toFixed(1)}KB`,
        ].filter(Boolean).join(' · ');
        controls.append(document.body, `
            <div class="modal-overlay" id="kbIndexPreviewModal"
                 ${controls.click((event, node) => { if(event.target===node)node.remove(); })} style="z-index:2200;">
                <div class="modal" style="max-width:820px;width:94%;max-height:85vh;display:flex;flex-direction:column;">
                    <div class="modal-header" style="flex-shrink:0;">
                        <div>
                            <h3 style="margin:0;font-size:15px;">📄 ${title}</h3>
                            <div style="font-size:11px;color:var(--text-muted);margin-top:4px;">${escapeHtml(meta)}</div>
                        </div>
                        <button class="btn-icon" ${controls.click(() => document.getElementById('kbIndexPreviewModal').remove())}>&times;</button>
                    </div>
                    <div class="modal-body" style="overflow:auto;flex:1;">${bodyHtml}</div>
                </div>
            </div>`);
    } catch (e) {
        showToast(`预览失败: ${e.message}`, 'error');
    }
}

/** 加载系统知识库（docs/ + dev-notes/，只读） */
async function loadSystemDocs() {
    const controls = createRenderActions();
    const container = document.getElementById('systemDocsList');
    if (!container) return;
    try {
        const data = await api('/knowledge/system');
        const docs = data.docs || [];
        if (!docs.length) {
            container.innerHTML = '<span style="color:var(--text-muted);font-size:12px;">暂无系统文档</span>';
            return;
        }
        const byGroup = { docs: [], devnotes: [] };
        docs.forEach(d => (byGroup[d.group] || byGroup.docs).push(d));

        const renderGroup = (title, icon, items) => {
            if (!items.length) return '';
            return `
                <div class="sys-doc-group">
                    <div class="sys-doc-group-title">${icon} ${title}（${items.length}）</div>
                    ${items.map(d => `
                        <div class="sys-doc-row" style="cursor:pointer;" ${controls.click(() => previewSystemDoc(d.filename))}>
                            <span class="sys-doc-name" title="${escapeHtml(d.display_name)}">${escapeHtml(d.display_name)}</span>
                            <span class="sys-doc-size">${Math.round(d.size / 1024 * 10) / 10}KB</span>
                            <button class="btn btn-xs btn-outline" ${controls.click(event => { event.stopPropagation(); previewSystemDoc(d.filename); })}>打开</button>
                        </div>
                    `).join('')}
                </div>
            `;
        };

        controls.mount(container, renderGroup('技术方案文档', '📄', byGroup.docs) +
            renderGroup('开发日志', '📝', byGroup.devnotes));
    } catch (e) {
        if (container) container.innerHTML = `<span style="color:var(--danger);font-size:12px;">加载失败: ${escapeHtml(e.message)}</span>`;
    }
}

/** 预览系统文档：走同一主舞台查看器 */
async function previewSystemDoc(filename) {
    try {
        const params = new URLSearchParams({ name: filename });
        if (projectState.currentProjectId) params.set('project_id', projectState.currentProjectId);
        const hit = await api(`/knowledge/index/lookup?${params}`);
        if (hit?.id) {
            openKnowledgeDocViewer(hit.id, { title: hit.display_name, filename: hit.filename });
            return;
        }
        showToast('未找到对应知识库文档', 'warning');
    } catch (e) {
        showToast(`打开失败: ${e.message}`, 'error');
    }
}

// ===================== 扫描路径管理 =====================

let _scanPaths = [];  // 当前项目的扫描路径列表（内存中维护）

async function loadKnowledgeScanPaths() {
    if (!projectState.currentProjectId) return;
    const container = document.getElementById('knowledgeScanPaths');
    if (!container) return;
    try {
        const data = await api(`/knowledge/projects/${projectState.currentProjectId}/scan-paths`);
        _scanPaths = data.scan_paths || [];
        _renderScanPaths(data);
    } catch (e) {
        if (container) container.innerHTML = `<span style="color:var(--danger);font-size:12px;">加载失败: ${escapeHtml(e.message)}</span>`;
    }
}

function _renderScanPaths(data) {
    const controls = createRenderActions();
    const container = document.getElementById('knowledgeScanPaths');
    if (!container) return;
    const paths = data.scan_paths || [];
    const suggestions = data.default_suggestions || [];

    let html = '';
    if (paths.length === 0 && suggestions.length === 0) {
        html = '<span style="color:var(--text-muted);font-size:12px;">暂未配置扫描路径，点击下方「＋ 添加路径」或使用建议路径。</span>';
    }

    // 已配置路径
    html += paths.map(p => `
        <div class="remote-row" style="align-items:center;">
            <span class="remote-name" style="min-width:100px;">${escapeHtml(p.path)}</span>
            <span class="remote-url" style="font-size:12px;">
                ${p.exists ? `<span style="color:var(--success)">✓ 存在</span> · ${p.file_count} 个文件` : '<span style="color:var(--text-muted)">目录不存在</span>'}
            </span>
            <span class="remote-actions">
                <label class="toggle-sm" title="${p.enabled ? '禁用' : '启用'}">
                    <input type="checkbox" ${p.enabled ? 'checked' : ''} ${controls.change((_event, node) => toggleScanPath(p.path, node.checked))}>
                    <span>${p.enabled ? '启用' : '停用'}</span>
                </label>
                <button class="btn btn-xs btn-danger-outline" ${controls.click(() => deleteScanPath(p.path))}>✕</button>
            </span>
        </div>
    `).join('');

    // 建议路径（未配置但在仓库中存在）
    if (suggestions.length > 0) {
        html += `<div style="margin-top:8px;font-size:12px;color:var(--text-muted);">建议添加：</div>`;
        html += suggestions.map(s => `
            <div class="remote-row" style="align-items:center;opacity:0.7;">
                <span class="remote-name" style="min-width:100px;">${escapeHtml(s.path)}</span>
                <span class="remote-url" style="font-size:12px;">${s.file_count} 个文件</span>
                <span class="remote-actions">
                    <button class="btn btn-xs btn-outline" ${controls.click(() => quickAddScanPath(s.path))}>+ 添加</button>
                </span>
            </div>
        `).join('');
    }

    controls.mount(container, html || '<span style="color:var(--text-muted);font-size:12px;">暂无扫描路径</span>');
}

async function _saveScanPaths() {
    await api(`/knowledge/projects/${projectState.currentProjectId}/scan-paths`, {
        method: 'PUT',
        body: { scan_paths: _scanPaths },
    });
    await loadKnowledgeScanPaths();
}

async function toggleScanPath(path, enabled) {
    _scanPaths = _scanPaths.map(p => p.path === path ? { ...p, enabled } : p);
    await _saveScanPaths();
}

async function deleteScanPath(path) {
    if (!confirm(`删除扫描路径「${path}」？`)) return;
    _scanPaths = _scanPaths.filter(p => p.path !== path);
    await _saveScanPaths();
}

async function quickAddScanPath(path) {
    _scanPaths = [..._scanPaths.filter(p => p.path !== path), { path, enabled: true }];
    await _saveScanPaths();
    showToast(`已添加路径 "${path}"`, 'success');
}

function toggleAddScanPath(open) {
    const section = document.getElementById('addScanPathSection');
    const btn = document.querySelector('#knowledgeSyncCard .add-remote-toggle');
    if (!section) return;
    section.style.display = open ? 'block' : 'none';
    if (btn) btn.textContent = open ? '－ 取消' : '＋ 添加路径';
    if (open) document.getElementById('newScanPath')?.focus();
}

async function addScanPath() {
    const path = (document.getElementById('newScanPath')?.value || '').trim();
    if (!path) { showToast('请输入路径', 'error'); return; }
    if (_scanPaths.find(p => p.path === path)) { showToast('路径已存在', 'warning'); return; }
    _scanPaths = [..._scanPaths, { path, enabled: true }];
    await _saveScanPaths();
    document.getElementById('newScanPath').value = '';
    toggleAddScanPath(false);
    showToast(`已添加路径 "${path}"`, 'success');
}

// ===================== 同步操作 =====================

async function previewSync() {
    if (!projectState.currentProjectId) return;
    const statusEl = document.getElementById('knowledgeSyncStatus');
    if (statusEl) statusEl.textContent = '扫描中...';
    try {
        const data = await api(`/knowledge/projects/${projectState.currentProjectId}/sync-preview`);
        if (statusEl) statusEl.textContent = '';

        const files = data.files || [];
        const lines = files.map(f =>
            `${f.would_skip ? '⚠️ 跳过' : '✓ 同步'} ${escapeHtml(f.path)} (${Math.round(f.size/1024*10)/10}KB)${f.skip_reason ? ' — ' + escapeHtml(f.skip_reason) : ''}`
        ).join('\n');

        const msg = files.length === 0
            ? '未发现可同步的 Markdown 文件（请检查扫描路径配置）'
            : `共 ${data.total} 个文件：${data.sync_count} 个将同步，${data.skipped_count} 个跳过\n\n${lines}`;

        alert(msg);
    } catch (e) {
        if (statusEl) statusEl.textContent = '';
        showToast(`预览失败: ${e.message}`, 'error');
    }
}

async function syncKnowledge() {
    if (!projectState.currentProjectId) return;
    const statusEl = document.getElementById('knowledgeSyncStatus');
    if (statusEl) statusEl.textContent = '同步中...';
    try {
        const data = await api(`/knowledge/projects/${projectState.currentProjectId}/sync-from-repo`, { method: 'POST' });
        if (statusEl) statusEl.textContent = `上次同步: ${new Date().toLocaleTimeString()}`;
        showToast(`同步完成：${data.synced.length} 个文件${data.skipped.length ? `，${data.skipped.length} 个跳过` : ''}`, 'success');
        await loadKnowledgeDocs();
    } catch (e) {
        if (statusEl) statusEl.textContent = '';
        showToast(`同步失败: ${e.message}`, 'error');
    }
}

/** 加载全局 + 项目知识库文档列表 */
async function loadKnowledgeDocs() {
    // 全局知识库
    const globalList = document.getElementById('globalDocsList');
    if (globalList) {
        globalList.innerHTML = '<div class="loading-sm">加载中...</div>';
        try {
            const res = await api('/knowledge/global');
            renderKnowledgeDocList(globalList, res.docs || [], 'global', null);
        } catch (e) {
            globalList.innerHTML = `<div class="empty-state-sm">加载失败: ${escHtml(e.message)}</div>`;
        }
    }

    // 项目知识库
    const projectList = document.getElementById('projectDocsList');
    if (projectList) {
        if (!projectState.currentProjectId) {
            projectList.innerHTML = '<div class="empty-state-sm">请先选择一个项目</div>';
            return;
        }
        projectList.innerHTML = '<div class="loading-sm">加载中...</div>';
        try {
            const res = await api(`/knowledge/projects/${projectState.currentProjectId}`);
            renderKnowledgeDocList(projectList, res.docs || [], 'project', projectState.currentProjectId);
        } catch (e) {
            projectList.innerHTML = `<div class="empty-state-sm">加载失败: ${escHtml(e.message)}</div>`;
        }
    }
}

/** 渲染文档卡片列表 */
function renderKnowledgeDocList(container, docs, scope, projectId) {
    const controls = createRenderActions();
    if (!docs || docs.length === 0) {
        container.innerHTML = '<div class="empty-state-sm">暂无文档，点击「+ 新建文档」添加</div>';
        return;
    }
    controls.mount(container, docs.map(doc => `
        <div class="knowledge-doc-item">
            <div class="knowledge-doc-info">
                <span class="knowledge-doc-icon">📄</span>
                <span class="knowledge-doc-name" style="cursor:pointer;" title="打开文档"
                      ${controls.click(() => previewSystemDoc(doc.filename))}>${escHtml(doc.filename)}</span>
                <span class="knowledge-doc-size">${_formatDocSize(doc.size || 0)}</span>
            </div>
            <div class="knowledge-doc-actions">
                <button class="btn-sm btn-ghost" ${controls.click(() => previewSystemDoc(doc.filename))}>打开</button>
                <button class="btn-sm btn-ghost" ${controls.click(() => showKnowledgeEditor(scope, projectId || null, doc.filename))}>编辑</button>
                <button class="btn-sm btn-danger-ghost" ${controls.click(() => deleteKnowledgeDoc(scope, projectId || null, doc.filename))}>删除</button>
            </div>
        </div>
    `).join(''));
}

function _formatDocSize(bytes) {
    if (bytes < 1024) return bytes + 'B';
    return (bytes / 1024).toFixed(1) + 'KB';
}

/** 打开知识库编辑器（新建或编辑） */
async function showKnowledgeEditor(scope, projectId, filename) {
    const controls = createRenderActions();
    _knowledgeEditorScope = scope;
    _knowledgeEditorFilename = filename || null;

    // 构建 modal
    const isNew = !filename;
    const title = isNew
        ? (scope === 'global' ? '新建全局文档' : '新建项目文档')
        : `编辑：${filename}`;

    let initialContent = '';
    if (!isNew) {
        try {
            const url = scope === 'global'
                ? `/knowledge/global/${encodeURIComponent(filename)}`
                : `/knowledge/projects/${projectId}/${encodeURIComponent(filename)}`;
            const data = await api(url);
            initialContent = data.content || '';
        } catch (e) {
            showToast('加载文档失败: ' + e.message, 'error');
            return;
        }
    }

    const modalId = 'knowledgeEditorModal';
    let modal = document.getElementById(modalId);
    if (modal) modal.remove();

    modal = document.createElement('div');
    modal.id = modalId;
    modal.className = 'modal-overlay active';
    controls.mount(modal, `
        <div class="modal modal-lg">
            <div class="modal-header">
                <h3 class="modal-title">${escHtml(title)}</h3>
                <button class="btn-icon" ${controls.click(() => closeKnowledgeEditor())}>&times;</button>
            </div>
            <div class="modal-body">
                ${isNew ? `
                <div class="form-group" style="margin-bottom:12px;">
                    <label>文件名（.md）</label>
                    <input id="knowledgeDocFilename" type="text"
                        placeholder="例如: coding-standards.md" />
                </div>` : ''}
                <div class="form-group">
                    <label>内容（Markdown）</label>
                    <textarea id="knowledgeDocContent" class="knowledge-editor-textarea"
                        placeholder="# 文档标题&#10;&#10;在此填写知识库内容..."
                        rows="18">${escHtml(initialContent)}</textarea>
                </div>
            </div>
            <div class="modal-footer">
                <button class="btn btn-secondary" ${controls.click(() => closeKnowledgeEditor())}>取消</button>
                <button class="btn btn-primary" ${controls.click(() => saveKnowledgeDoc(scope, projectId || null))}>保存</button>
            </div>
        </div>
    `);
    document.body.appendChild(modal);

    // 聚焦到内容或文件名输入框
    setTimeout(() => {
        const filenameInput = document.getElementById('knowledgeDocFilename');
        const contentInput = document.getElementById('knowledgeDocContent');
        if (filenameInput) filenameInput.focus();
        else if (contentInput) contentInput.focus();
    }, 50);
}

/** 关闭知识库编辑器 */
function closeKnowledgeEditor() {
    const modal = document.getElementById('knowledgeEditorModal');
    if (modal) modal.remove();
    _knowledgeEditorScope = null;
    _knowledgeEditorFilename = null;
}

/** 保存知识库文档（新建或更新） */
async function saveKnowledgeDoc(scope, projectId) {
    const isNew = !_knowledgeEditorFilename;
    let filename = _knowledgeEditorFilename;

    if (isNew) {
        const filenameInput = document.getElementById('knowledgeDocFilename');
        if (!filenameInput || !filenameInput.value.trim()) {
            showToast('请输入文件名', 'error');
            return;
        }
        filename = filenameInput.value.trim();
    }

    const contentEl = document.getElementById('knowledgeDocContent');
    const content = contentEl ? contentEl.value : '';

    const url = scope === 'global'
        ? '/knowledge/global'
        : `/knowledge/projects/${projectId}`;

    const saveBtn = document.querySelector('#knowledgeEditorModal .btn-primary');
    if (saveBtn) { saveBtn.disabled = true; saveBtn.textContent = '保存中...'; }

    try {
        await api(url, { method: 'PUT', body: { filename, content } });
        showToast('文档已保存', 'success');
        closeKnowledgeEditor();
        // 刷新设置页列表 + 全局知识库 modal（如果打开着）
        if (document.getElementById('globalDocsList')) loadKnowledgeDocs();
        if (document.getElementById('globalKnowledgeModalList')) _loadGlobalKnowledgeIntoModal();
    } catch (e) {
        showToast('保存失败: ' + e.message, 'error');
        if (saveBtn) { saveBtn.disabled = false; saveBtn.textContent = '保存'; }
    }
}

/** 删除知识库文档 */
async function deleteKnowledgeDoc(scope, projectId, filename) {
    if (!confirm(`确认删除文档「${filename}」？此操作不可撤销。`)) return;

    const url = scope === 'global'
        ? `/knowledge/global/${encodeURIComponent(filename)}`
        : `/knowledge/projects/${projectId}/${encodeURIComponent(filename)}`;

    try {
        await api(url, { method: 'DELETE' });
        showToast(`「${filename}」已删除`, 'success');
        if (document.getElementById('globalDocsList')) loadKnowledgeDocs();
        if (document.getElementById('globalKnowledgeModalList')) _loadGlobalKnowledgeIntoModal();
    } catch (e) {
        showToast('删除失败: ' + e.message, 'error');
    }
}

// ==================== Agent 技能系统（Tool Use）====================

async function syncAgentToolsState(enabled) {
    const toggle = document.getElementById('agentToolsToggle');
    const label = document.getElementById('agentToolsLabel');
    if (!toggle || !label || toggle.dataset.pending) return;
    toggle.dataset.pending = '1';
    toggle.disabled = true;
    try {
        let state;
        if (typeof enabled === 'boolean') {
            label.textContent = '正在保存…';
            try {
                state = await api('/settings/agent-tools', { method: 'POST', body: { enabled } });
                showToast('开关已保存', 'success');
            } catch (err) {
                showToast('保存失败：' + err.message, 'warning');
                // 若响应在保存后丢失，不能假设服务仍是上一次的状态。
            }
        }
        state = state ?? await api('/settings/agent-tools');
        toggle.checked = state.enabled;
        toggle.indeterminate = false;
        label.textContent = state.enabled ? '已开启' : '已关闭';
        label.style.color = state.enabled ? 'var(--accent)' : 'var(--text-muted)';
        toggle.disabled = false;
    } catch {
        toggle.indeterminate = true;
        label.textContent = '状态未知，重新打开设置可重试';
        label.style.color = 'var(--text-muted)';
    } finally {
        delete toggle.dataset.pending;
    }
}

function loadAgentToolsStatus() { return syncAgentToolsState(); }
function toggleAgentTools(enabled) { return syncAgentToolsState(enabled); }

export {
    _formatKbSnippet,
    _previewKnowledgeIndexModal,
    addScanPath,
    getMermaidTheme,
    kbBrowseNavHtml,
    loadAgentToolsStatus,
    loadKnowledgeIndexBrowser,
    loadSettingsKnowledge,
    previewSync,
    showKnowledgeEditor,
    showProjectSkillMarketplace,
    showSystemSettingsModal,
    syncKnowledge,
    toggleAddScanPath,
    toggleAgentTools,
};
