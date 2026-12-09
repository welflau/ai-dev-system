import { LOG_PANEL_MAX_ENTRIES, pad, showToast } from './agents.js';
import { api, requestRaw } from './api.js';
import { _normalizeChatFilePath } from './chat-files.js';
import { createRenderActions, uiNode } from './dom/list-controls.js';
import { escapeHtml } from './dom/text.js';
import { isVideoFile, mountVideoPreview } from './dom/video-preview.js';
import { switchTab } from './navigation.js';
import { getMermaidTheme } from './settings.js';
import { adsShell } from './shell.js';
import { activityState, projectState, repoState } from './state.js';

// ==================== 仓库文件浏览 ====================

// 记录当前激活的文件树节点


/* 一个项目可以有多个仓库：主路径 + extra_paths + 项目根下浅扫出来的嵌套仓库，
 * git 和 P4 各一批（后端 /repos 负责识别，见 backend/api/repos.py）。
 *
 * 一条仓库可以**同时**属于两边 —— 项目 OG 的 I:\A_Works\OG2\P4\UE5 既是 git 仓库、
 * 又在 P4 client root 下。后端用 also_p4 标记，两个子 Tab 下都会出现。
 *
 * 前端不自己判断 vcs 类型：判据（.git / .p4config / p4 where 三级）在
 * backend/vcs_detector.py 里，抄过来就是两份判据各改各的。 */

      // 当前子 Tab
     // 当前仓库的 key（后端给的路径哈希，不是绝对路径）
let _repoPageSeq = 0;
      // 已经加载过 repos 的 projectId，切项目时重置
     // 插件贡献的目录 Tab（UE/Unity 引擎目录等）
// 从聊天/时间轴/日志跳过来时置位：这些入口给的是主仓库相对路径，
// 不能落到用户上次选的那个仓库上（见 openRepoFileFromChat）


/** 记住用户在每个项目上选的子 Tab / 仓库 */
function _repoPrefKey(pid) { return `ads_repo_pref_${pid}`; }
function _saveRepoPref() {
    if (!projectState.currentProjectId) return;
    try {
        localStorage.setItem(_repoPrefKey(projectState.currentProjectId),
            JSON.stringify({ vcs: repoState.repoVcsTab, key: repoState.repoCurrentKey }));
    } catch {}
}
function _loadRepoPref(pid) {
    try { return JSON.parse(localStorage.getItem(_repoPrefKey(pid)) || '{}'); }
    catch { return {}; }
}

/** 当前子 Tab 下可选的仓库 */
function _reposForCurrentTab() {
    if (repoState.repoVcsTab === 'p4') return repoState.repoList.p4 || [];
    // 「其他」（配置里写着但实际不是仓库的路径）挂在 Git 侧：
    // 一条都不显示会让用户以为「仓库配置」里加的路径没生效
    return [...(repoState.repoList.git || []), ...(repoState.repoList.other || [])];
}

function _currentRepo() {
    return (repoState.repoList.repos || []).find(r => r.key === repoState.repoCurrentKey) || null;
}

/** 当前子 Tab 如果是插件贡献的目录（root:<plugin>.<id>），返回那条根。 */
function _currentWorkspaceRoot() {
    if (!repoState.repoVcsTab || !repoState.repoVcsTab.startsWith('root:')) return null;
    const id = repoState.repoVcsTab.slice(5);
    return (repoState.workspaceRoots || []).find(r => r.id === id) || null;
}

function _workspaceApiPath(relPath, kind) {
    const root = _currentWorkspaceRoot();
    if (!root) return '';
    const q = relPath ? `?path=${encodeURIComponent(relPath)}` : '';
    return `/projects/${projectState.currentProjectId}/workspace-roots/${encodeURIComponent(root.id)}/${kind}${q}`;
}

/** 当前仓库是不是项目主仓库 —— 是的话继续走老的 /git/* 接口，
 *  这样分支切换、提交记录、聊天里的文件跳转全都不用改 */
function _isPrimaryRepo() {
    const r = _currentRepo();
    return !r || r.source === 'primary';
}

/**
 * 仓库页入口。先识别仓库 → 渲染子 Tab 和选择器 → 再加载当前仓库的根层。
 *
 * 替代原来直接 loadRepoTree() 的入口：那个版本只认 projects.git_repo_path
 * 一个仓库，而且一次性递归拉整棵树（OG 项目 103 万文件，打开必卡死）。
 */
async function loadRepoPage(forceRefresh = false) {
    if (!projectState.currentProjectId) {
        const c = document.getElementById('repoTree');
        if (c) c.innerHTML = '<div class="empty-state"><div class="emoji">📂</div><p>请先选择项目</p></div>';
        return;
    }

    const projectId = projectState.currentProjectId;
    const request = ++_repoPageSeq;
    const isCurrent = () => projectId === projectState.currentProjectId && request === _repoPageSeq;
    // 切项目要重新识别；同一项目内切回来用缓存
    if (forceRefresh || repoState.repoLoadedFor !== projectState.currentProjectId) {
        try {
            const q = forceRefresh ? '?refresh=1' : '';
            const list = await api(`/projects/${projectId}/repos${q}`);
            const roots = await _fetchWorkspaceRoots(projectId);
            if (!isCurrent()) return;
            repoState.repoList = list;
            repoState.repoLoadedFor = projectState.currentProjectId;

            const pref = _loadRepoPref(projectState.currentProjectId);
            const all = repoState.repoList.repos || [];
            // 恢复上次选的仓库；没有/失效就回到主仓库
            const prefRepo = all.find(r => r.key === pref.key);
            if (prefRepo) {
                repoState.repoCurrentKey = prefRepo.key;
                repoState.repoVcsTab = pref.vcs === 'p4' ? 'p4' : 'git';
            } else {
                const primary = all.find(r => r.source === 'primary') || all[0];
                repoState.repoCurrentKey = primary ? primary.key : '';
                repoState.repoVcsTab = (primary && primary.vcs === 'p4') ? 'p4' : 'git';
            }
            // 选中的仓库不在当前子 Tab 里（比如上次在 P4，这次项目没 P4）
            if (!_reposForCurrentTab().some(r => r.key === repoState.repoCurrentKey)) {
                repoState.repoVcsTab = repoState.repoVcsTab === 'git' ? 'p4' : 'git';
                if (!_reposForCurrentTab().some(r => r.key === repoState.repoCurrentKey)) {
                    repoState.repoVcsTab = 'git';
                    const first = _reposForCurrentTab()[0];
                    repoState.repoCurrentKey = first ? first.key : repoState.repoCurrentKey;
                }
            }
            repoState.workspaceRoots = roots;
            if ((pref.vcs || '').startsWith('root:')
                && repoState.workspaceRoots.some(r => ('root:' + r.id) === pref.vcs)) {
                repoState.repoVcsTab = pref.vcs;
            }
        } catch (e) {
            if (!isCurrent()) return;
            console.warn('仓库识别失败，退回单仓库模式:', e);
            repoState.repoList = { git: [], p4: [], other: [], repos: [] };
            repoState.repoCurrentKey = '';
            repoState.workspaceRoots = [];
        }
    }

    _applyForcePrimary();
    _renderRepoVcsBar();
    await loadRepoTree();
}

/** 把当前仓库强制回到主仓库（聊天文件跳转等入口用） */
function _applyForcePrimary() {
    if (!repoState.repoForcePrimaryOnce) return;
    repoState.repoForcePrimaryOnce = false;
    const primary = (repoState.repoList.repos || []).find(r => r.source === 'primary');
    if (!primary) return;   // 没识别到主仓库时保持原样，viewRepoFile 会退回 /git/file
    repoState.repoCurrentKey = primary.key;
    repoState.repoVcsTab = primary.vcs === 'p4' && !(repoState.repoList.git || []).some(r => r.key === primary.key)
        ? 'p4' : 'git';
    _saveRepoPref();
}

/** 渲染子 Tab 计数 + 仓库选择器 */
function _renderRepoVcsBar() {
    const counts = repoState.repoList.counts || { git: 0, p4: 0, other: 0 };
    const gitTotal = (counts.git || 0) + (counts.other || 0);

    const cg = document.getElementById('repoVcsCountGit');
    const cp = document.getElementById('repoVcsCountP4');
    if (cg) cg.textContent = gitTotal ? String(gitTotal) : '';
    if (cp) cp.textContent = counts.p4 ? String(counts.p4) : '';

    document.querySelectorAll('#repoVcsTabs .inner-tab:not([data-workspace-root])').forEach(btn => {
        const which = btn.dataset.vcsTab;
        const n = which === 'p4' ? (counts.p4 || 0) : gitTotal;
        btn.classList.toggle('active', which === repoState.repoVcsTab);
        // 为空时置灰但**不隐藏** —— 隐藏了用户会以为这个功能没做
        btn.classList.toggle('disabled', n === 0);
        btn.title = n === 0
            ? (which === 'p4' ? '这个项目没有检测到 P4 workspace' : '这个项目没有检测到 Git 仓库')
            : `${n} 个仓库`;
    });
    _renderWorkspaceRootTabs();

    // P4 子 Tab 下没有分支和提交记录的概念，藏掉对应控件
    const isGit = repoState.repoVcsTab === 'git';
    const branchSel = document.getElementById('repoBranchSelect');
    const logBtn = document.getElementById('gitLogToggleBtn');
    if (branchSel) branchSel.style.display = isGit ? '' : 'none';
    if (logBtn) logBtn.style.display = isGit ? '' : 'none';
    if (!isGit) {
        const logPanel = document.getElementById('gitLogPanel');
        if (logPanel && logPanel.style.display !== 'none') toggleGitLogPanel();
    }

    _renderRepoPicker();
}

/** 插件贡献的目录 Tab，跟在 Git / P4 后面。有没有、叫什么，由插件决定。 */
function _renderWorkspaceRootTabs() {
    const bar = document.getElementById('repoVcsTabs');
    if (!bar) return;
    bar.querySelectorAll('.inner-tab[data-workspace-root]').forEach(el => el.remove());
    (repoState.workspaceRoots || []).forEach(root => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'inner-tab';
        btn.dataset.vcsTab = 'root:' + root.id;
        btn.dataset.workspaceRoot = root.id;
        if (!root.available) btn.classList.add('disabled');
        if (('root:' + root.id) === repoState.repoVcsTab) btn.classList.add('active');
        btn.title = root.available
            ? (root.path || root.label || '')
            : (root.message || '未定位到目录');
        const label = document.createElement('span');
        label.textContent = root.label || '引擎目录';
        btn.appendChild(label);
        btn.addEventListener('click', () => switchRepoVcsTab('root:' + root.id));
        bar.appendChild(btn);
    });
}

async function _fetchWorkspaceRoots(projectId = projectState.currentProjectId) {
    try {
        const rows = await api(`/projects/${projectId}/workspace-roots`);
        return Array.isArray(rows) ? rows : [];
    } catch (e) {
        console.warn('插件目录识别失败:', e);
        return [];
    }
}

async function _ensureWorkspaceRoots() {
    if (!projectState.currentProjectId) return [];
    if (repoState.repoLoadedFor === projectState.currentProjectId && Array.isArray(repoState.workspaceRoots) && repoState.workspaceRoots.length) {
        return repoState.workspaceRoots;
    }
    if (repoState.workspaceRoots && repoState.workspaceRoots._for === projectState.currentProjectId) return repoState.workspaceRoots;
    const projectId = projectState.currentProjectId;
    const rows = await _fetchWorkspaceRoots(projectId);
    if (projectState.currentProjectId !== projectId) return [];
    rows._for = projectId;
    repoState.workspaceRoots = rows;
    return rows;
}

/** 绝对路径落在某个插件工作区根（引擎安装目录）下面时，返回根内相对路径。 */
function _matchWorkspaceAbsolute(roots, rawPath) {
    const p = String(rawPath || '').replace(/\\/g, '/');
    if (!/^[A-Za-z]:\//.test(p)) return null;
    const lower = p.toLowerCase();
    let best = null;
    for (const root of roots || []) {
        if (!root || !root.available || !root.path) continue;
        const base = String(root.path).replace(/\\/g, '/').replace(/\/+$/, '');
        if (!base) continue;
        const baseLower = base.toLowerCase();
        if (lower === baseLower || lower.startsWith(baseLower + '/')) {
            if (!best || base.length > best.len) {
                best = {
                    len: base.length,
                    workspaceRootId: root.id,
                    path: p.slice(base.length).replace(/^\/+/, ''),
                };
            }
        }
    }
    if (!best || !best.path) return null;
    return { workspaceRootId: best.workspaceRootId, path: best.path };
}

/** 模型有时不写盘符，只写 Engine/Source/... 或从 Engine 目录起的 Source/Runtime/... */
async function _probeWorkspaceRelative(roots, relPath) {
    const rel = String(relPath || '').replace(/\\/g, '/').replace(/^\/+/, '');
    if (!rel || /^[A-Za-z]:\//.test(rel)) return null;
    if (!/^(Engine\/|Source\/Runtime\/)/i.test(rel)) return null;
    for (const root of roots || []) {
        if (!root || !root.available || !root.id) continue;
        const candidates = [rel];
        if (/^Source\//i.test(rel)) candidates.push('Engine/' + rel);
        for (const candidate of candidates) {
            try {
                await api(`/projects/${projectState.currentProjectId}/workspace-roots/${encodeURIComponent(root.id)}/file?path=${encodeURIComponent(candidate)}`);
                return { workspaceRootId: root.id, path: candidate };
            } catch {}
        }
    }
    return null;
}

async function _resolveChatFileTarget(rawPath) {
    const roots = await _ensureWorkspaceRoots();
    const absolute = _matchWorkspaceAbsolute(roots, rawPath);
    if (absolute) return absolute;
    const norm = _normalizeChatFilePath(rawPath);
    if (!norm) return null;
    if (/^[A-Za-z]:\//.test(norm)) return null;
    const probed = await _probeWorkspaceRelative(roots, norm);
    if (probed) return probed;
    return { path: norm, workspaceRootId: '' };
}

function _renderRepoPicker() {
    const controls = createRenderActions();
    const el = document.getElementById('repoPicker');
    if (!el) return;
    const ws = _currentWorkspaceRoot();
    if (ws) {
        if (!ws.available) {
            el.innerHTML = `<span class="repo-picker-empty">${escapeHtml(ws.message || '未定位到目录')}</span>`;
            return;
        }
        el.innerHTML = `<span class="repo-picker-single" title="${escapeHtml(ws.path)}">
            <span class="repo-badge">引擎目录</span>
            <span class="repo-picker-path">${escapeHtml(ws.path)}</span></span>`;
        return;
    }
    const list = _reposForCurrentTab();

    if (!list.length) {
        el.innerHTML = `<span class="repo-picker-empty">${
            repoState.repoVcsTab === 'p4' ? '未检测到 P4 workspace' : '未检测到 Git 仓库'}</span>`;
        return;
    }

    const cur = list.find(r => r.key === repoState.repoCurrentKey) || list[0];

    // 单仓库不渲染选择器，只显示路径 —— 多一个只有一项的下拉框纯属噪音
    if (list.length === 1) {
        el.innerHTML = `<span class="repo-picker-single" title="${escapeHtml(cur.path)}">
            ${_repoBadgeHtml(cur)}<span class="repo-picker-path">${escapeHtml(cur.path)}</span></span>`;
        return;
    }

    controls.mount(el, `<label class="repo-picker-label">仓库</label>
        <select class="branch-select repo-picker-select" ${controls.change((_event, node) => switchRepo(node.value))}>
            ${list.map(r => `<option value="${escapeHtml(r.key)}" ${r.key === cur.key ? 'selected' : ''}>
                ${escapeHtml(r.name)} — ${escapeHtml(r.path)}</option>`).join('')}
        </select>
        ${_repoBadgeHtml(cur)}`);
}

/** 仓库的来源/类型徽标 */
function _repoBadgeHtml(r) {
    if (!r) return '';
    const tags = [];
    if (r.source === 'primary') tags.push(['primary', '主仓库']);
    else if (r.source === 'detected') tags.push(['detected', '自动发现']);
    if (r.vcs === 'none') tags.push(['warn', '非仓库']);
    // 两栖：既是 git 仓库又在 P4 workspace 下，两个子 Tab 都会出现，标一下免得以为看重了
    if (r.also_p4 && repoState.repoVcsTab === 'git') tags.push(['p4', '同时在 P4']);
    if (r.also_p4 && repoState.repoVcsTab === 'p4') tags.push(['git', '同时是 Git']);
    if (r.writable === false) tags.push(['warn', '只读']);
    if (r.label) tags.push(['', r.label]);
    return tags.map(([c, t]) =>
        `<span class="repo-badge ${c}">${escapeHtml(t)}</span>`).join('');
}

function switchRepoVcsTab(vcs) {
    if (vcs === repoState.repoVcsTab) return;
    repoState.repoVcsTab = vcs;
    const list = _reposForCurrentTab();
    // 当前仓库在新 Tab 里也存在（两栖仓库）就保持选中，否则取第一个
    if (!list.some(r => r.key === repoState.repoCurrentKey)) {
        repoState.repoCurrentKey = list.length ? list[0].key : '';
    }
    _saveRepoPref();
    _renderRepoVcsBar();
    loadRepoTree();
}

function switchRepo(key) {
    if (!key || key === repoState.repoCurrentKey) return;
    repoState.repoCurrentKey = key;
    _saveRepoPref();
    _renderRepoVcsBar();
    loadRepoTree();
}

let _repoSearchTimer = null;
let _repoSearchSeq = 0;

/** 标题栏过滤框。空串回到目录树；有字则按文件名/路径在当前仓库里搜。 */
function _repoSearchInput(val) {
    const q = (val || '').trim();
    clearTimeout(_repoSearchTimer);
    if (!q) {
        _repoSearchSeq++;
        loadRepoTree();
        return;
    }
    const seq = ++_repoSearchSeq;
    _repoSearchTimer = setTimeout(() => _repoRunSearch(q, seq), 280);
}

async function _repoRunSearch(q, seq) {
    const container = document.getElementById('repoTree');
    if (!container) return;
    const ws = _currentWorkspaceRoot();
    if (ws) {
        if (!ws.available) {
            container.innerHTML = `<div class="empty-state"><div class="emoji">🧩</div><p>${escapeHtml(ws.message || '未定位到目录')}</p></div>`;
            return;
        }
        container.innerHTML = '<div class="empty-state"><div class="emoji">🔍</div><p>正在过滤…</p></div>';
        try {
            const data = await api(
                `/projects/${projectState.currentProjectId}/workspace-roots/${encodeURIComponent(ws.id)}/search?q=${encodeURIComponent(q)}`
            );
            if (seq !== _repoSearchSeq) return;
            _renderRepoSearchHits(container, data);
        } catch (e) {
            if (seq !== _repoSearchSeq) return;
            container.innerHTML = `<div class="empty-state"><div class="emoji">❌</div><p>过滤失败: ${escapeHtml(e.message || e)}</p></div>`;
        }
        return;
    }
    if (!repoState.repoCurrentKey) {
        container.innerHTML = '<div class="empty-state"><div class="emoji">🔍</div><p>还没识别到仓库，无法过滤</p></div>';
        return;
    }
    container.innerHTML = '<div class="empty-state"><div class="emoji">🔍</div><p>正在过滤…</p></div>';
    try {
        const data = await api(
            `/projects/${projectState.currentProjectId}/repos/${encodeURIComponent(repoState.repoCurrentKey)}/search?q=${encodeURIComponent(q)}`
        );
        if (seq !== _repoSearchSeq) return;
        const input = document.getElementById('repoFileSearch');
        if (input && input.value.trim() !== q) return;
        _renderRepoSearchHits(container, data);
    } catch (e) {
        if (seq !== _repoSearchSeq) return;
        container.innerHTML = `<div class="empty-state"><div class="emoji">❌</div><p>过滤失败: ${escapeHtml(e.message || e)}</p></div>`;
    }
}

function _renderRepoSearchHits(container, data) {
    const controls = createRenderActions();
    const entries = data.entries || [];
    if (!entries.length) {
        container.innerHTML = '<div class="empty-state"><div class="emoji">🔍</div><p>没有匹配的文件</p></div>';
        return;
    }
    const rows = entries.map(node => {
        const isDir = node.type === 'directory';
        const ext = isDir ? '' : (node.name.split('.').pop() || '').toLowerCase();
        const icon = isDir ? '📁' : getFileIcon(ext);
        const size = !isDir && node.size ? formatFileSize(node.size) : '';
        const open = isDir ? () => _repoBrowseDir(node.path) : (_event, el) => viewRepoFile(node.path, el);
        return `<div class="tree-item ${isDir ? 'tree-dir' : 'tree-file'} repo-search-hit"${isDir ? '' : ' draggable="true"'} data-path="${escapeHtml(node.path)}" title="${isDir ? '' : '双击在新标签页打开'}" ${controls.click(open)}>
            <span class="tree-arrow"> </span>
            <span class="tree-icon">${icon}</span>
            <span class="tree-name">${escapeHtml(node.name)}</span>
            <span class="tree-size">${size}</span>
            <span class="repo-search-path" title="${escapeHtml(node.path)}">${escapeHtml(node.path)}</span>
        </div>`;
    }).join('');
    const more = data.truncated
        ? `<div class="tree-truncated">⋯ 只显示前 ${data.limit || entries.length} 条，缩小关键字可以更准</div>`
        : '';
    controls.mount(container, `<div class="repo-search-count">${entries.length} 个匹配${data.truncated ? '+' : ''}</div>`
        + rows + more);
}

/** 从过滤结果点进一个目录：清空过滤框，只展开这一层。 */
async function _repoBrowseDir(relPath) {
    const controls = createRenderActions();
    const input = document.getElementById('repoFileSearch');
    if (input) input.value = '';
    const request = ++_repoSearchSeq;
    const container = document.getElementById('repoTree');
    if (!container) return;
    container.innerHTML = '<div class="empty-state"><div class="emoji">⏳</div><p>加载中...</p></div>';
    try {
        const data = await _fetchRepoLevel(relPath);
        if (request !== _repoSearchSeq) return;
        const back = `<div class="tree-item tree-dir" ${controls.click(() => loadRepoTree())}>
            <span class="tree-arrow"> </span><span class="tree-icon">↩</span>
            <span class="tree-name">返回根目录</span></div>`;
        controls.mount(container, back + renderFileTree(data.entries || [], 0, controls) + _truncHintHtml(data));
    } catch (e) {
        if (request !== _repoSearchSeq) return;
        container.innerHTML = `<div class="empty-state"><div class="emoji">❌</div><p>加载失败: ${escapeHtml(e.message)}</p></div>`;
    }
}

async function loadRepoTree() {
    const controls = createRenderActions();
    const container = document.getElementById('repoTree');
    if (!container) return;
    const pendingQ = (document.getElementById('repoFileSearch')?.value || '').trim();
    if (pendingQ) {
        return _repoRunSearch(pendingQ, ++_repoSearchSeq);
    }
    const request = ++_repoSearchSeq;
    if (!projectState.currentProjectId) {
        container.innerHTML = '<div class="empty-state"><div class="emoji">📂</div><p>请先选择项目</p></div>';
        return;
    }

    container.innerHTML = '<div class="empty-state"><div class="emoji">⏳</div><p>加载中...</p></div>';
    repoState.activeTreeItem = null;

    const repo = _currentRepo();
    const ws = _currentWorkspaceRoot();
    if (!ws && !repo && (repoState.repoList.repos || []).length) {
        container.innerHTML = '<div class="empty-state"><div class="emoji">📂</div><p>请先选择仓库</p></div>';
        return;
    }

    // Git 子 Tab 显示分支；P4 没有分支，显示 Stream（//depot/...）
    const branchTag = document.getElementById('repoBranchTag');
    if (ws) {
        if (branchTag) branchTag.style.display = 'none';
        if (!ws.available) {
            container.innerHTML = `<div class="empty-state"><div class="emoji">🧩</div><p>${escapeHtml(ws.message || '未定位到目录')}</p></div>`;
            return;
        }
    } else if (branchTag) {
        if (repoState.repoVcsTab === 'p4') {
            const stream = (repo && repo.p4 && repo.p4.stream) || '';
            branchTag.textContent = stream ? stream : '';
            branchTag.title = stream ? `当前 Stream：${stream}` : '未关联 Stream';
            branchTag.style.display = stream ? '' : 'none';
        } else {
            const b = repo && repo.vcs === 'git' ? (repo.git?.branch || '') : '';
            branchTag.textContent = b ? '🌿 ' + b : '';
            branchTag.title = b ? `当前分支：${b}` : '';
            branchTag.style.display = b ? '' : 'none';
        }
    }
    if (_isPrimaryRepo() && repoState.repoVcsTab === 'git') {
        loadRepoBranchSelector(repo?.git?.branch || '');
    }

    try {
        const data = await _fetchRepoLevel('');
        if (request !== _repoSearchSeq) return;
        const entries = data.entries || [];
        if (!entries.length) {
            container.innerHTML = '<div class="empty-state"><div class="emoji">📂</div><p>仓库为空或尚未初始化</p></div>';
            return;
        }
        controls.mount(container, renderFileTree(entries, 0, controls)
            + _truncHintHtml(data));
    } catch (err) {
        if (request !== _repoSearchSeq) return;
        container.innerHTML = `<div class="empty-state"><div class="emoji">❌</div><p>加载失败: ${escapeHtml(err.message)}</p></div>`;
    }
}

/** 拉某个目录的**一层**内容。
 *  没识别到仓库时退回老的 /git/tree（它现在也有深度上限，见 git_manager.get_file_tree） */
async function _fetchRepoLevel(relPath) {
    const ws = _currentWorkspaceRoot();
    if (ws) {
        const q = relPath ? `?path=${encodeURIComponent(relPath)}` : '';
        return await api(`/projects/${projectState.currentProjectId}/workspace-roots/${encodeURIComponent(ws.id)}/tree${q}`);
    }
    if (repoState.repoCurrentKey) {
        const q = relPath ? `?path=${encodeURIComponent(relPath)}` : '';
        return await api(`/projects/${projectState.currentProjectId}/repos/${repoState.repoCurrentKey}/tree${q}`);
    }
    const tree = await api(`/projects/${projectState.currentProjectId}/git/tree`);
    return { entries: tree.children || [], truncated: false, total: (tree.children || []).length };
}

function _truncHintHtml(data) {
    if (!data || !data.truncated) return '';
    return `<div class="tree-truncated">⋯ 条目过多，仅显示前 ${data.limit || 500} 项（共 ${data.total} 项）</div>`;
}

/**
 * 渲染一层树节点。**不递归**渲染子目录 —— 子节点等点开时才拉。
 *
 * 老版本是把整棵树的 JSON 一次递归渲染完。对 69 个文件的项目没问题，
 * 对 OG 那种 103 万文件的仓库连接口都返回不了。
 */
function renderFileTree(nodes, depth, controls) {
    let html = '';
    // 目录在前、文件在后（后端已经这么排了，这里兜底老接口的数据）
    const dirs = nodes.filter(n => n.type === 'directory');
    const files = nodes.filter(n => n.type !== 'directory' && n.type !== 'truncated');
    const sorted = [...dirs, ...files];

    for (const node of sorted) {
        const indentStyle = depth > 0 ? `style="--depth:${depth}"` : '';
        if (node.type === 'directory') {
            // has_children 是后端给的（scandir 取第一项就返回，不递归数）；
            // 老接口没有这个字段，就看 children 有没有内容
            const hasChildren = node.has_children !== undefined
                ? node.has_children
                : !!(node.children && node.children.length);
            // 老接口会把 children 直接带过来，带了就算已加载
            const preloaded = Array.isArray(node.children) && node.children.length > 0;
            html += `<div class="tree-item tree-dir" ${indentStyle}
                ${controls.click((_event, el) => toggleTreeDir(el))}
                data-depth="${depth}"
                data-dir-path="${escapeHtml(node.path)}"
                data-loaded="${preloaded ? '1' : '0'}"
                data-has-children="${hasChildren ? '1' : '0'}">
                <span class="tree-arrow">${hasChildren ? '▸' : ' '}</span>
                <span class="tree-icon">📁</span>
                <span class="tree-name">${escapeHtml(node.name)}</span>
                ${node.truncated ? '<span class="tree-count" title="条目过多，展开查看">⋯</span>' : ''}
            </div>`;
            // 子容器一律先建好且折叠，展开时往里填
            html += `<div class="tree-children collapsed">${
                preloaded ? renderFileTree(node.children, depth + 1, controls) : ''}</div>`;
        } else {
            const ext = node.name.split('.').pop().toLowerCase();
            const icon = getFileIcon(ext);
            const size = node.size ? formatFileSize(node.size) : '';
            html += `<div class="tree-item tree-file" draggable="true" ${indentStyle} data-path="${escapeHtml(node.path)}" data-depth="${depth}" title="双击在新标签页打开" ${controls.click((_event, el) => viewRepoFile(node.path, el))}>
                <span class="tree-arrow"> </span>
                <span class="tree-icon">${icon}</span>
                <span class="tree-name">${escapeHtml(node.name)}</span>
                <span class="tree-size">${size}</span>
            </div>`;
        }
    }
    return html;
}

async function toggleTreeDir(el) {
    const controls = createRenderActions();
    const children = el.nextElementSibling;
    if (!children || !children.classList.contains('tree-children')) return;

    if (el.classList.contains('loading')) return;
    const arrow = el.querySelector('.tree-arrow');
    const icon = el.querySelector('.tree-icon');

    // 空目录没什么可展开的
    if (el.dataset.hasChildren === '0' && el.dataset.loaded !== '1') return;

    // 首次展开才拉数据（懒加载的关键：一层一个请求，而不是开页面拉整棵树）
    if (el.dataset.loaded !== '1') {
        el.classList.add('loading');
        if (arrow) arrow.textContent = '◌';
        try {
            const depth = parseInt(el.dataset.depth || '0', 10);
            const data = await _fetchRepoLevel(el.dataset.dirPath || '');
            controls.mount(children, renderFileTree(data.entries || [], depth + 1, controls)
                + _truncHintHtml(data));
            el.dataset.loaded = '1';
            children.classList.add('collapsed'); // 重试成功也展开本次结果
        } catch (e) {
            children.innerHTML = `<div class="tree-load-error" style="--depth:${
                parseInt(el.dataset.depth || '0', 10) + 1}">加载失败: ${escapeHtml(e.message)}</div>`;
            children.classList.remove('collapsed');
            if (arrow) arrow.textContent = '↻';
            return;  // 保持未加载，下次点击可重试。
        } finally {
            el.classList.remove('loading');
        }
    }

    const collapsed = children.classList.toggle('collapsed');
    if (arrow) arrow.textContent = '▸▾'[collapsed ? 0 : 1];
    if (icon) icon.textContent = collapsed ? '📁' : '📂';
}

async function loadRepoBranchSelector(currentBranch) {
    const select = document.getElementById('repoBranchSelect');
    if (!select || !projectState.currentProjectId) return;
    try {
        const data = await api(`/projects/${projectState.currentProjectId}/git/branches`);
        const branches = data.branches || [];
        select.innerHTML = branches.map(b =>
            `<option value="${escapeHtml(b)}" ${b === currentBranch ? 'selected' : ''}>🌿 ${escapeHtml(b)}</option>`
        ).join('');
    } catch {}
}

async function switchRepoBranch(branch) {
    if (!branch || !projectState.currentProjectId) return;
    try {
        await api(`/projects/${projectState.currentProjectId}/git/switch-branch`, {
            method: 'POST', body: { branch }
        });
        showToast(`已切换到分支: ${branch}`, 'success');
        loadRepoTree();
    } catch (e) {
        showToast(`切换分支失败: ${e.message}`, 'error');
    }
}

let _modelViewerLoading = null;
function ensureModelViewer() {
    if (window.customElements && customElements.get('model-viewer')) return Promise.resolve();
    if (_modelViewerLoading) return _modelViewerLoading;
    _modelViewerLoading = new Promise((resolve, reject) => {
        const s = document.createElement('script');
        s.type = 'module';
        s.src = '/static/vendor/model-viewer.min.js';
        s.onload = () => resolve();
        s.onerror = () => {
            _modelViewerLoading = null;
            reject(new Error('3D 预览组件加载失败'));
        };
        document.head.appendChild(s);
    });
    return _modelViewerLoading;
}

/** glb/gltf 预览。拖拽旋转，滚轮缩放。 */
function mountModelPreview(container, rawUrl, fileName) {
    if (!container) return;
    const safeName = escapeHtml(fileName || 'model');
    const safeUrl = String(rawUrl || '').replace(/"/g, '&quot;');
    container.innerHTML = `<div class="model-preview">
        <div class="model-preview-loading">正在加载 3D 模型…</div>
        <model-viewer src="${safeUrl}" alt="${safeName}" camera-controls touch-action="pan-y" auto-rotate shadow-intensity="0.6" exposure="1"></model-viewer>
    </div>`;
    const viewer = container.querySelector('model-viewer');
    const loading = container.querySelector('.model-preview-loading');
    const fail = (msg) => { if (loading) loading.textContent = msg; };
    if (viewer) {
        viewer.addEventListener('load', () => { if (loading) loading.remove(); });
        viewer.addEventListener('error', () => fail('3D 模型加载失败'));
    }
    ensureModelViewer().catch(() => fail('3D 预览组件加载失败'));
}

/** 双击仓库树里的文件：开到主舞台新标签。单击仍走右侧预览。 */
function openRepoFileInTab(path) {
    if (!path || !projectState.currentProjectId) return;
    if (_currentWorkspaceRoot()) {
        viewRepoFile(path, null);
        return;
    }
    if (typeof adsShell === 'undefined' || !adsShell.openMain || !(adsShell.isProjectShell && adsShell.isProjectShell())) {
        viewRepoFile(path, null);
        return;
    }
    const primary = _isPrimaryRepo();
    const branch = document.getElementById('repoBranchSelect')?.value || '';
    adsShell.openMain({
        type: 'file',
        path,
        repoKey: primary ? '' : (repoState.repoCurrentKey || ''),
        branch: primary ? branch : '',
    });
}

function _bindRepoFileDblClick() {
    const tree = document.getElementById('repoTree');
    if (!tree || tree.dataset.dblBound === '1') return;
    tree.dataset.dblBound = '1';
    tree.addEventListener('dblclick', (e) => {
        const item = e.target.closest('.tree-item.tree-file');
        if (!item) return;
        const path = item.dataset.path;
        if (!path) return;
        e.preventDefault();
        openRepoFileInTab(path);
    });
}


async function viewRepoFile(path, itemEl) {
    const controls = createRenderActions();
    // 激活选中态
    if (repoState.activeTreeItem) repoState.activeTreeItem.classList.remove('active');
    if (itemEl) { itemEl.classList.add('active'); repoState.activeTreeItem = itemEl; }

    const previewPanel = document.getElementById('repoFilePreview');
    const fileName = path.split('/').pop();
    const ext = fileName.includes('.') ? fileName.split('.').pop().toLowerCase() : '';

    controls.mount(previewPanel, `
        <div class="file-preview-header">
            <div class="file-preview-path">
                <span class="file-preview-icon">${getFileIcon(ext)}</span>
                <span title="${escapeHtml(path)}">${escapeHtml(path)}</span>
            </div>
            <div class="file-preview-actions">
                ${isVideoFile(path) ? '' : `<button class="icon-btn" ${controls.click(() => copyFileContent())} title="复制内容">⎘ 复制</button>`}
            </div>
        </div>
        <div class="file-info-bar" id="fileInfoBar">
            <span class="file-info-loading">⏳ 加载中...</span>
        </div>
        <div class="file-code-wrap" id="fileCodeWrap">
            <div class="file-loading">加载中...</div>
        </div>
    `);

    const codeWrap = document.getElementById('fileCodeWrap');
    const infoBar = document.getElementById('fileInfoBar');

    // 先判断扩展名：图片和 3D 模型走 file-raw，不碰文本 API（后端对二进制返回 404）
    const imgExts = ['png', 'jpg', 'jpeg', 'gif', 'svg', 'webp', 'ico', 'bmp'];
    const modelExts = ['glb', 'gltf'];
    const wsRaw = _workspaceApiPath(path, 'file-raw');
    const rawUrl = wsRaw
        ? `/api${wsRaw}`
        : (_isPrimaryRepo()
            ? `/api/projects/${projectState.currentProjectId}/git/file-raw?path=${encodeURIComponent(path)}`
            : `/api/projects/${projectState.currentProjectId}/repos/${repoState.repoCurrentKey}/file-raw?path=${encodeURIComponent(path)}`);
    if (isVideoFile(path)) {
        infoBar.textContent = `${ext.toUpperCase()} · 视频`;
        mountVideoPreview(codeWrap, rawUrl, fileName);
        return;
    }
    if (modelExts.includes(ext)) {
        infoBar.innerHTML = `
            <span class="file-info-badge">${escapeHtml(ext)}</span>
            <span class="file-info-item"><span class="file-info-label">类型</span>3D 模型</span>
            <span class="file-info-item">拖拽旋转，滚轮缩放</span>
        `;
        mountModelPreview(codeWrap, rawUrl, fileName);
        return;
    }
    if (imgExts.includes(ext)) {
        infoBar.innerHTML = `
            <span class="file-info-badge">${escapeHtml(ext)}</span>
            <span class="file-info-item"><span class="file-info-label">类型</span>图像</span>
        `;
        const wrap = uiNode('div', 'file-preview-img');
        const img = document.createElement('img');
        img.alt = fileName;
        img.style.cssText = 'max-width:100%;max-height:500px;border-radius:6px;';
        img.addEventListener('error', () => wrap.replaceChildren(uiNode('div', 'file-error', '图片加载失败：' + path)), {once:true});
        img.src = rawUrl;
        wrap.append(img);
        codeWrap.replaceChildren(wrap);
        return;
    }

    try {
        // 传入当前文件浏览器选中的分支（从分支下拉选择器读取）
        const repoBranch = document.getElementById('repoBranchSelect')?.value || '';
        const branchParam = repoBranch ? `&branch=${encodeURIComponent(repoBranch)}` : '';
        // 主仓库继续走 /git/file（它支持按分支读历史版本）；
        // 其他仓库走 /repos/{key}/file，只能读工作区当前内容（第一版够用）
        const url = _workspaceApiPath(path, 'file')
            || (_isPrimaryRepo()
                ? `/projects/${projectState.currentProjectId}/git/file?path=${encodeURIComponent(path)}${branchParam}`
                : `/projects/${projectState.currentProjectId}/repos/${repoState.repoCurrentKey}/file?path=${encodeURIComponent(path)}`);
        const data = await api(url);
        if (!codeWrap.isConnected) return;
        const content = (data.content || '').replace(/\r\n/g, '\n').replace(/\r/g, '\n');
        const size = data.size ? formatFileSize(data.size) : '';
        const lines = content.split('\n');
        const lineCount = lines.length;

        // 更新信息栏
        infoBar.innerHTML = `
            <span class="file-info-badge">${escapeHtml(ext || 'txt')}</span>
            ${size ? `<span class="file-info-item"><span class="file-info-label">大小</span>${size}</span>` : ''}
            <span class="file-info-item"><span class="file-info-label">行数</span>${lineCount}</span>
            <span class="file-info-item"><span class="file-info-label">编码</span>UTF-8</span>
        `;

        // Markdown 渲染预览
        if (ext === 'md' || ext === 'markdown') {
            codeWrap._mdFilePath = path;  // 传递 md 文件路径，用于解析相对图片
            renderMarkdown(codeWrap, content, infoBar);
            // 预览/源码切换按钮
            const actions = document.querySelector('.file-preview-actions');
            if (actions && !actions.querySelector('.md-toggle')) {
                const toggleBtn = document.createElement('button');
                toggleBtn.className = 'icon-btn md-toggle';
                toggleBtn.title = '切换源码/预览';
                toggleBtn.textContent = '< > 源码';
                toggleBtn.onclick = () => toggleMarkdownView(codeWrap, content, ext, toggleBtn);
                actions.prepend(toggleBtn);
            }
            return;
        }

        // 超大文件提示
        if (lineCount > 2000) {
            codeWrap.innerHTML = `<div class="file-too-large">⚠️ 文件过大（${lineCount} 行），仅显示前 500 行</div>`;
            renderCodeWithLineNumbers(codeWrap, lines.slice(0, 500).join('\n'), ext, path);
            return;
        }

        renderCodeWithLineNumbers(codeWrap, content, ext, path);
    } catch (err) {
        codeWrap.innerHTML = `<div class="file-error">❌ 加载失败: ${escapeHtml(err.message)}</div>`;
        infoBar.innerHTML = `<span class="file-info-error">错误: ${escapeHtml(err.message)}</span>`;
    }
}

function _splitMdFrontmatter(content) {
    const text = String(content || '').replace(/^\uFEFF/, '');
    const m = text.match(/^---\r?\n([\s\S]*?)\r?\n---\r?\n?/);
    if (!m) return { front: '', body: text };
    return { front: m[1].replace(/\s+$/, ''), body: text.slice(m[0].length) };
}

/** 先把公式和普通代码块摘出来，避免 marked 把公式里的下划线当成斜体。 */
function _stashMdMath(body) {
    const items = [];
    const fences = [];
    const put = (tex, display) => {
        const token = `MATHTOKEN${items.length}END`;
        items.push({ tex: String(tex || '').trim(), display: !!display });
        return token;
    };
    let s = String(body || '').replace(/```[\s\S]*?```/g, (block) => {
        const math = block.match(/^```(?:math|latex|katex)\s*\n([\s\S]*?)```$/i);
        if (math) return put(math[1], true);
        const token = `FENCETOKEN${fences.length}END`;
        fences.push(block);
        return token;
    });
    s = s.replace(/\$\$([\s\S]+?)\$\$/g, (_, tex) => put(tex, true));
    s = s.replace(/\\\[([\s\S]+?)\\\]/g, (_, tex) => put(tex, true));
    s = s.replace(/\\\(([\s\S]+?)\\\)/g, (_, tex) => put(tex, false));
    s = s.replace(/(?<!\\)\$(?!\$)(\S(?:[^\n$]*?\S)?)\$(?!\$)/g, (_, tex) => put(tex, false));
    s = s.replace(/FENCETOKEN(\d+)END/g, (_, i) => fences[+i] || '');
    return { text: s, items };
}

/** 文档预览：YAML 头单独成块，正文按 CommonMark 分段，不把单个换行当成 &lt;br&gt;。 */
function _renderMdDocument(content) {
    const { front, body } = _splitMdFrontmatter(content);
    const stashed = _stashMdMath(body);
    let html = '';
    if (front) {
        html += `<pre class="md-frontmatter"><code class="language-yaml">${escapeHtml(front)}</code></pre>`;
    }
    if (!window.marked) {
        html += escapeHtml(stashed.text);
    } else {
        try {
            marked.setOptions({ gfm: true, breaks: false, highlight: null });
            html += marked.parse(stashed.text);
        } catch (e) {
            html += `<p style="color:var(--ads-c-f87171)">Markdown 渲染失败: ${escapeHtml(e.message)}</p>`;
        }
    }
    html = html.replace(/MATHTOKEN(\d+)END/g, (_, i) => {
        const item = stashed.items[+i];
        if (!item) return '';
        const cls = item.display ? 'md-math md-math-display' : 'md-math';
        return `<span class="${cls}" data-tex="${escapeHtml(item.tex)}"></span>`;
    });
    // 仓库文档和上传附件都可能包含原始 HTML。保留文档排版和公式标记，
    // 不允许页面控件、事件或 ADS 的 data-ui-* 动作进入预览。
    if (!window.DOMPurify) return '<pre>' + escapeHtml(content) + '</pre>';
    return window.DOMPurify.sanitize(html, {
        ALLOWED_TAGS: 'a abbr b blockquote br code dd del details div dl dt em h1 h2 h3 h4 h5 h6 hr i img input kbd li ol p pre s samp small span strong sub summary sup table tbody td th thead tr ul'.split(' '),
        ALLOWED_ATTR: 'alt align checked class colspan data-tex disabled height href open rowspan src start title type width'.split(' '),
        ALLOW_DATA_ATTR: false, ALLOW_ARIA_ATTR: false,
    });
}

function _loadStyleOnce(href) {
    if (document.querySelector(`link[href="${href}"]`)) return;
    const link = document.createElement('link');
    link.rel = 'stylesheet';
    link.href = href;
    document.head.appendChild(link);
}

function _loadScriptOnce(src) {
    const found = document.querySelector(`script[src="${src}"]`);
    const wait = (script) => new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error(src)), 15000);
        const ok = () => { clearTimeout(timer); script.dataset.loaded = '1'; resolve(); };
        const fail = () => { clearTimeout(timer); reject(new Error(src)); };
        if (script.dataset.loaded === '1') { clearTimeout(timer); resolve(); return; }
        script.addEventListener('load', ok, { once: true });
        script.addEventListener('error', fail, { once: true });
    });
    if (found) return wait(found);
    const script = document.createElement('script');
    script.src = src;
    document.head.appendChild(script);
    return wait(script);
}

let _katexReady = null;
function _ensureKatex() {
    if (window.katex) return Promise.resolve();
    if (_katexReady) return _katexReady;
    _loadStyleOnce('https://cdnjs.cloudflare.com/ajax/libs/KaTeX/0.18.11/katex.min.css');
    _katexReady = _loadScriptOnce('https://cdnjs.cloudflare.com/ajax/libs/KaTeX/0.18.11/katex.min.js')
        .catch((e) => { _katexReady = null; throw e; });
    return _katexReady;
}

let _mermaidReady = null;
function _ensureMermaid() {
    if (window.mermaid) return Promise.resolve();
    if (_mermaidReady) return _mermaidReady;
    _mermaidReady = _loadScriptOnce('https://cdnjs.cloudflare.com/ajax/libs/mermaid/10.9.3/mermaid.min.js')
        .then(() => {
            if (!window.mermaid) throw new Error('mermaid');
            window.mermaid.initialize({
                startOnLoad: false,
                theme: getMermaidTheme(),
                securityLevel: 'strict',
                fontFamily: 'Segoe UI, PingFang SC, Microsoft YaHei, sans-serif',
            });
        })
        .catch((e) => { _mermaidReady = null; throw e; });
    return _mermaidReady;
}

function _renderMdMath(root) {
    const nodes = [...root.querySelectorAll('.md-math')];
    if (!nodes.length) return;
    _ensureKatex().then(() => {
        if (!root.isConnected) return;
        nodes.forEach(el => {
            const tex = el.dataset.tex || '';
            try {
                window.katex.render(tex, el, {
                    displayMode: el.classList.contains('md-math-display'),
                    throwOnError: false,
                    strict: 'ignore',
                });
            } catch (e) {
                el.textContent = tex;
                el.classList.add('md-math-error');
            }
        });
    }).catch(() => {
        nodes.forEach(el => {
            el.textContent = el.dataset.tex || '';
            el.classList.add('md-math-error');
        });
    });
}

function _renderMdMermaid(root) {
    const blocks = [...root.querySelectorAll('pre code.language-mermaid, pre code.lang-mermaid')];
    if (!blocks.length) return;
    const hosts = blocks.map(code => {
        const pre = code.parentElement;
        const host = document.createElement('div');
        host.className = 'mermaid';
        host.textContent = code.textContent || '';
        host.dataset.mermaidSource = host.textContent;  // 供切换主题时重绘
        if (pre && pre.tagName === 'PRE') pre.replaceWith(host);
        return host;
    });
    _ensureMermaid().then(() => {
        const live = hosts.filter(el => el.isConnected);
        if (!live.length) return;
        return window.mermaid.run({ nodes: live });
    }).catch(() => {
        hosts.forEach(el => {
            if (!el.isConnected) return;
            el.classList.add('md-diagram-error');
            el.textContent = '图表渲染失败';
        });
    });
}

function _highlightMdCode(root) {
    if (!root) return;
    root.querySelectorAll('pre code').forEach(block => {
        const lang = (block.className || '').toLowerCase();
        if (lang.includes('mermaid')) return;
        if (window.hljs && !block.classList.contains('hljs')) hljs.highlightElement(block);
    });
    _renderMdMath(root);
    _renderMdMermaid(root);
}

function renderMarkdown(container, content, infoBar) {
    if (!window.marked) {
        // fallback: 当 CDN 未加载时退化为代码展示
        renderCodeWithLineNumbers(container, content, 'md');
        return;
    }

    let html = _renderMdDocument(content);

    // 修复 md 中的相对图片路径 → 仓库文件 API
    if (projectState.currentProjectId && container._mdFilePath) {
        const mdDir = container._mdFilePath.substring(0, container._mdFilePath.lastIndexOf('/') + 1);
        html = html.replace(/<img\s+src="(?!https?:\/\/|\/)(.*?)"/g, (match, src) => {
            const fullPath = mdDir + src;
            return `<img src="/api/projects/${projectState.currentProjectId}/git/file-raw?path=${encodeURIComponent(fullPath)}"`;
        });
    }

    container.innerHTML = `<div class="md-preview">${html}</div>`;
    container.dataset.mode = 'preview';
    _highlightMdCode(container);
}

function toggleMarkdownView(container, content, ext, btn) {
    const mode = container.dataset.mode || 'preview';
    if (mode === 'preview') {
        // 切换到源码模式
        renderCodeWithLineNumbers(container, content, ext);
        container.dataset.mode = 'source';
        btn.textContent = '👁 预览';
        btn.classList.add('active');
    } else {
        // 切换回预览模式
        renderMarkdown(container, content);
        container.dataset.mode = 'preview';
        btn.textContent = '< > 源码';
        btn.classList.remove('active');
    }
}

/** v0.19.1 二进制内容启发判定：有 NUL 字节或高比例不可打印字符就视为二进制 */
function _looksLikeBinary(s) {
    if (!s || typeof s !== 'string') return false;
    // 采样前 4KB，避免整文件扫描
    const sample = s.length > 4096 ? s.slice(0, 4096) : s;
    if (sample.indexOf(' ') !== -1) return true;
    let nonprint = 0;
    for (let i = 0; i < sample.length; i++) {
        const c = sample.charCodeAt(i);
        // 可打印 ASCII + 常见空白 + 非 ASCII 全部算"正常"
        if (c < 32 && c !== 9 && c !== 10 && c !== 13) nonprint++;
    }
    return sample.length > 0 && nonprint / sample.length > 0.15;
}

function renderCodeWithLineNumbers(container, content, ext, path) {
    // 统一换行符：CRLF/CR → LF，防止行号与高亮内容错位
    content = (content || '').replace(/\r\n/g, '\n').replace(/\r/g, '\n');
    // v0.19.1 二进制文件占位
    if (_looksLikeBinary(content)) {
        const fname = path ? path.split('/').pop() : '(未知文件)';
        container.innerHTML = `
            <div class="file-binary-placeholder">
                <div class="emoji" style="font-size:48px;">📦</div>
                <div style="margin-top:8px; font-size:13px; color:var(--text-muted);">
                    二进制文件，无法在浏览器预览
                </div>
                <div style="margin-top:4px; font-size:11px; color:var(--text-muted);">
                    ${escapeHtml(fname)}
                </div>
            </div>
        `;
        return;
    }

    // 尝试语法高亮
    let highlighted = '';
    const langMap = {
        py: 'python', js: 'javascript', ts: 'typescript',
        jsx: 'javascript', tsx: 'typescript',
        html: 'html', css: 'css', scss: 'scss',
        md: 'markdown', json: 'json', yml: 'yaml', yaml: 'yaml',
        toml: 'ini', ini: 'ini', env: 'ini',
        sh: 'bash', bash: 'bash', zsh: 'bash', ps1: 'powershell',
        sql: 'sql', dockerfile: 'dockerfile',
        go: 'go', rs: 'rust', java: 'java', cpp: 'cpp', cc: 'cpp',
        c: 'c', h: 'cpp', hpp: 'cpp',
        cs: 'csharp',  // v0.19.1：UE 的 .cs / .Build.cs / .Target.cs
        rb: 'ruby', php: 'php', swift: 'swift', kt: 'kotlin',
        xml: 'xml',
        uproject: 'json', uplugin: 'json',  // v0.19.1 UE 配置走 JSON 高亮
        vue: 'html', svelte: 'html',
    };
    // 文件名特殊处理：Dockerfile / Makefile / *.Build.cs / *.Target.cs 等
    const fname = (path || '').split('/').pop() || '';
    let lang = langMap[ext] || '';
    if (!lang) {
        if (/^dockerfile(\.|$)/i.test(fname)) lang = 'dockerfile';
        else if (/^makefile$/i.test(fname)) lang = 'makefile';
        else if (/\.(build|target)\.cs$/i.test(fname)) lang = 'csharp';
    }

    try {
        if (lang && window.hljs) {
            highlighted = hljs.highlight(content, { language: lang, ignoreIllegals: true }).value;
        } else if (window.hljs) {
            highlighted = hljs.highlightAuto(content, Object.values(langMap)).value;
        }
    } catch (e) {
        highlighted = '';
    }

    const lines = content.split('\n');
    // hljs 输出行数与 lines 可能不一致（trailing newline 等原因），以 lines 为准
    const hlLines = highlighted ? highlighted.split('\n') : null;

    // 行号内联到每行内容前，彻底避免 gutter/code 两列高度不同步的错位问题
    const codeHtml = lines.map((rawLine, i) => {
        const lineContent = (hlLines && hlLines[i] !== undefined)
            ? hlLines[i]
            : escapeHtml(rawLine);
        return `<span class="code-line"><span class="line-num">${i + 1}</span>${lineContent}</span>`;
    }).join('');

    container.innerHTML = `
        <div class="code-block" data-raw="${escapeHtml(content)}">
            <pre class="code-content hljs"><code>${codeHtml}</code></pre>
        </div>
    `;
}

function copyFileContent() {
    const block = document.querySelector('.code-block');
    if (!block) return;
    const raw = block.getAttribute('data-raw') || '';
    navigator.clipboard.writeText(raw).then(() => {
        showToast('已复制到剪贴板', 'success');
    }).catch(() => {
        showToast('复制失败，请手动选择', 'warning');
    });
}

/**
 * 从产出文件点击文件链接 → 切换分支 → 跳转到仓库文件页并打开预览
 */
async function openArtifactFile(filePath, branch) {
    // 切换到仓库文件 tab
    switchTab('repo');
    // 产出文件记的也是主仓库相对路径 + 主仓库的分支名
    repoState.repoForcePrimaryOnce = true;

    // 如果有分支名，同步选中分支选择器（不做实际 switch-branch，由 viewRepoFile 带 branch 参数读取）
    if (branch) {
        const sel = document.getElementById('repoBranchSelect');
        if (sel) {
            // 如果选项已存在则直接选中，否则等 tab 加载完再处理
            const opt = Array.from(sel.options).find(o => o.value === branch);
            if (opt) sel.value = branch;
        }
    }

    // 等待 tab 渲染后打开文件预览（带分支参数，不依赖工作目录）
    setTimeout(() => viewRepoFileWithBranch(filePath, branch, null), 400);
}

async function viewRepoFileWithBranch(path, branch, itemEl) {
    // 临时设置分支选择器的值，再调用 viewRepoFile
    if (branch) {
        const sel = document.getElementById('repoBranchSelect');
        if (sel) sel.value = branch;
    }
    await viewRepoFile(path, itemEl);
}

async function toggleGitLogPanel() {
    const panel = document.getElementById('gitLogPanel');
    const btn = document.getElementById('gitLogToggleBtn');
    const workspace = panel.closest('.repo-workspace');
    const isHidden = panel.style.display === 'none';
    panel.style.display = isHidden ? 'flex' : 'none';
    if (workspace) workspace.classList.toggle('with-log', isHidden);
    if (btn) btn.classList.toggle('active', isHidden);
    if (isHidden) loadGitLog();
}

async function loadGitLog() {
    const controls = createRenderActions();
    const list = document.getElementById('gitLogList');
    list.innerHTML = '<div class="log-panel-empty">⏳ 加载中...</div>';

    try {
        const data = await api(`/projects/${projectState.currentProjectId}/git/log?limit=50`);
        const commits = data.commits || [];
        if (commits.length === 0) {
            list.innerHTML = '<div class="log-panel-empty">暂无提交记录</div>';
            return;
        }

        controls.mount(list, commits.map(c => `
            <div class="git-commit-item" data-sha="${escapeHtml(c.hash)}" ${controls.click((_event, node) => toggleCommitDiff(node))}>
                <div class="git-commit-top">
                    <span class="git-commit-hash">${escapeHtml(c.short_hash)}</span>
                    <span class="git-commit-time">${formatTime(c.date)}</span>
                </div>
                <div class="git-commit-msg">${escapeHtml(c.message)}</div>
                <div class="git-commit-author">👤 ${escapeHtml(c.author)}</div>
                <div class="git-commit-diff" style="display:none;"></div>
            </div>
        `).join(''));
    } catch (err) {
        list.innerHTML = `<div class="log-panel-empty">加载失败: ${err.message}</div>`;
    }
}

/** v0.19.1：点击 commit 条目展开/收起 diff */
async function toggleCommitDiff(itemEl) {
    const controls = createRenderActions();
    const diffEl = itemEl.querySelector('.git-commit-diff');
    const sha = itemEl.dataset.sha;
    if (!diffEl || !sha) return;

    // 已展开 → 收起
    if (diffEl.style.display !== 'none') {
        diffEl.style.display = 'none';
        itemEl.classList.remove('expanded');
        return;
    }

    // 首次展开 → 拉数据
    itemEl.classList.add('expanded');
    diffEl.style.display = 'block';
    if (diffEl.dataset.loaded === '1') return;

    diffEl.innerHTML = '<div class="diff-loading">⏳ 加载 diff...</div>';
    try {
        const data = await api(`/projects/${projectState.currentProjectId}/git/commit/${sha}`);
        controls.mount(diffEl, renderCommitDiff(data, controls));
        diffEl.dataset.loaded = '1';
    } catch (e) {
        diffEl.innerHTML = `<div class="diff-error">加载失败: ${escapeHtml(e.message)}</div>`;
    }
}

/** v0.19.1：渲染 commit 的文件级 diff（行级高亮 + 折叠未变化大段） */
function renderCommitDiff(commit, controls) {
    if (!commit || !Array.isArray(commit.files)) return '<div class="diff-error">commit 数据为空</div>';
    const files = commit.files;
    if (files.length === 0) return '<div class="diff-empty">无文件变更</div>';

    let html = `<div class="commit-diff-wrap" ${controls.click(event => event.stopPropagation())}>`;
    html += `<div class="commit-diff-head">📑 ${files.length} 个文件变更</div>`;
    for (const f of files) {
        const stMap = {A: '新增', M: '修改', D: '删除', R: '重命名', C: '复制', T: '类型变更'};
        const statusLabel = stMap[f.status] || f.status || '?';
        const stats = f.binary
            ? '<span class="diff-stat-binary">二进制</span>'
            : `<span class="diff-stat-add">+${f.additions || 0}</span> <span class="diff-stat-del">-${f.deletions || 0}</span>`;
        const pathLabel = f.old_path
            ? `${escapeHtml(f.old_path)} → ${escapeHtml(f.path)}`
            : escapeHtml(f.path);

        html += `<details class="diff-file" ${files.length <= 3 ? 'open' : ''}>`;
        html += `<summary class="diff-file-head">
                    <span class="diff-file-status s-${escapeHtml(f.status || 'M')}">${escapeHtml(statusLabel)}</span>
                    <span class="diff-file-path">${pathLabel}</span>
                    <span class="diff-file-stats">${stats}</span>
                 </summary>`;
        if (f.binary) {
            html += `<div class="diff-file-binary">📦 二进制文件，无法展示</div>`;
        } else if (f.patch) {
            html += `<div class="diff-file-body">${renderDiffPatch(f.patch)}</div>`;
        } else {
            html += `<div class="diff-file-empty">（无差异内容）</div>`;
        }
        html += `</details>`;
    }
    html += `</div>`;
    return html;
}

/** 把 unified diff 文本转成行级高亮 HTML；连续 10+ 行未变化自动折叠 */
function renderDiffPatch(patch) {
    const lines = patch.split('\n');
    const out = [];
    let ctxBuf = [];

    const flushCtx = () => {
        if (ctxBuf.length === 0) return;
        if (ctxBuf.length > 10) {
            const firstFew = ctxBuf.slice(0, 3);
            const lastFew = ctxBuf.slice(-3);
            const hiddenCount = ctxBuf.length - 6;
            out.push(firstFew.map(l => `<span class="d-ctx">${escapeHtml(l)}</span>`).join('\n'));
            out.push(`<details class="d-fold"><summary>… ${hiddenCount} 行未变化 …</summary><pre class="d-fold-pre">${escapeHtml(ctxBuf.slice(3, -3).join('\n'))}</pre></details>`);
            out.push(lastFew.map(l => `<span class="d-ctx">${escapeHtml(l)}</span>`).join('\n'));
        } else {
            out.push(ctxBuf.map(l => `<span class="d-ctx">${escapeHtml(l)}</span>`).join('\n'));
        }
        ctxBuf = [];
    };

    for (const l of lines) {
        if (l.startsWith('+++') || l.startsWith('---') || l.startsWith('diff --git ') || l.startsWith('index ') || l.startsWith('new file mode') || l.startsWith('deleted file mode') || l.startsWith('similarity index') || l.startsWith('rename from') || l.startsWith('rename to')) {
            flushCtx();
            out.push(`<span class="d-hdr">${escapeHtml(l)}</span>`);
        } else if (l.startsWith('@@')) {
            flushCtx();
            out.push(`<span class="d-hunk">${escapeHtml(l)}</span>`);
        } else if (l.startsWith('+')) {
            flushCtx();
            out.push(`<span class="d-add">${escapeHtml(l)}</span>`);
        } else if (l.startsWith('-')) {
            flushCtx();
            out.push(`<span class="d-del">${escapeHtml(l)}</span>`);
        } else {
            // 上下文行
            ctxBuf.push(l);
        }
    }
    flushCtx();
    return `<pre class="diff-patch">${out.join('\n')}</pre>`;
}

function getFileIcon(ext) {
    const icons = {
        py: '🐍', js: '📜', ts: '📘', jsx: '⚛️', tsx: '⚛️',
        html: '🌐', css: '🎨', scss: '🎨', sass: '🎨',
        md: '📝', json: '📋', yml: '⚙️', yaml: '⚙️', toml: '⚙️', ini: '⚙️',
        txt: '📄', sh: '💻', bash: '💻', zsh: '💻',
        go: '🐹', rs: '🦀', java: '☕', cpp: '⚡', c: '⚡', rb: '💎',
        php: '🐘', swift: '🍎', kt: '🎯',
        dockerfile: '🐳', sql: '🗃️', xml: '📰',
        png: '🖼️', jpg: '🖼️', jpeg: '🖼️', svg: '🖼️', gif: '🖼️', webp: '🖼️',
        mp4: '🎬', webm: '🎬', mov: '🎬', m4v: '🎬', ogv: '🎬',
        zip: '📦', tar: '📦', gz: '📦',
        pdf: '📕', doc: '📘', docx: '📘',
        env: '🔑', gitignore: '🚫', lock: '🔒',
    };
    return icons[ext] || '📄';
}

function formatFileSize(bytes) {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatTime(dateStr) {
    if (!dateStr) return '-';
    try {
        // SQLite 时间 "YYYY-MM-DD HH:MM:SS" 需把空格换成 T 才能被所有浏览器正确解析
        const normalized = typeof dateStr === 'string' ? dateStr.replace(' ', 'T') : dateStr;
        const d = new Date(normalized);
        if (isNaN(d.getTime())) return String(dateStr).slice(0, 16); // 兜底截断原始字符串
        return `${pad(d.getMonth() + 1)}/${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
    } catch { return String(dateStr).slice(0, 16); }
}


/** 渲染文件路径 badge + 打开目录按钮（共三处详情面板复用） */
function _renderFileBadge(rawPath, displayText, controls) {
    if (!rawPath) return '';
    const safeRaw  = escapeHtml(rawPath);
    const safeDisp = escapeHtml(displayText || rawPath);
    const openBtn  = `<button ${controls.click(() => openPathInExplorer(rawPath))}
        title="在文件管理器中打开"
        style="margin-left:4px;padding:2px 6px;font-size:10px;border:1px solid var(--border-color);
               border-radius:3px;background:var(--bg-elevated);color:var(--text-muted);
               cursor:pointer;vertical-align:middle;line-height:1;">📂</button>`;
    return `<code style="font-size:10px;background:var(--bg-elevated);padding:2px 7px;border-radius:3px;
            color:var(--text-secondary);" title="${safeRaw}">${safeDisp}</code>${openBtn}`;
}

async function openPathInExplorer(path, copyOnNetworkError = false) {
    try {
        await api('/system/open_path', { method: 'POST', body: { path } });
        showToast('已请求在文件管理器中打开', 'success');
    } catch (e) {
        if (copyOnNetworkError && e instanceof TypeError && navigator.clipboard) {
            try {
                await navigator.clipboard.writeText(path);
                showToast('未能连接服务，路径已复制', 'warning');
                return;
            } catch { /* 复制未成功，继续显示原始错误。 */ }
        }
        showToast('无法打开：' + e.message, 'error');
    }
}


// ==================== 服务健康检查 ====================

let serverLogsExpanded = false;

function initServerHealthCheck() {
    addLog('info', '前端已加载，开始连接后端服务...');
    checkServerHealth();
    // 定期检查后端健康状态
    setInterval(checkServerHealth, 30000); // 每30秒检查一次
}

// toggleLogs 已废弃（旧服务日志面板已移除，使用 Docking 面板）

async function checkServerHealth() {
    try {
        const start = Date.now();
        const resp = await requestRaw('/api/health', { method: 'GET', cache: 'no-store' });
        const duration = Date.now() - start;

        if (resp.ok) {
            const data = await resp.json();
            addLog('success', `后端服务正常 (${duration}ms) - 版本: ${data.version || 'unknown'}`);
            updateLLMStatusIndicator('available');
        } else {
            addLog('error', `后端服务异常 (${resp.status})`);
            updateLLMStatusIndicator('error');
        }
    } catch (e) {
        addLog('error', `无法连接后端服务: ${e.message}`);
        updateLLMStatusIndicator('error');
    }
}

function addLog(level, message) {
    const content = document.getElementById('logPanelEntries');
    if (!content) return;

    // 移除空状态提示
    const empty = content.querySelector('.log-panel-empty');
    if (empty) empty.remove();

    const now = new Date();
    const time = formatDateTime(now);
    const levelEmoji = {
        info: 'ℹ️',
        success: '✅',
        warning: '⚠️',
        error: '❌'
    }[level] || '•';

    const levelMap = { info: 'INFO', success: 'INFO', warning: 'WARN', error: 'ERROR' };

    const entry = document.createElement('div');
    entry.className = `log-entry ${level}`;
    entry.innerHTML = `
        <span class="log-entry-time">${escapeHtml(time)}</span>
        <span class="log-entry-level ${levelMap[level] || 'info'}">${levelEmoji}</span>
        <span class="log-entry-agent">System</span>
        <span class="log-entry-msg">${escapeHtml(message)}</span>
    `;

    // 应用当前过滤条件（addLog 之前缺少此步骤导致新条目绕过过滤）
    const _agentFilter = document.getElementById('logAgentFilter')?.value || '';
    const _levelFilter = (document.getElementById('logLevelFilter')?.value || '').toLowerCase();
    const _kwFilter    = (document.getElementById('logSearchInput')?.value || '').trim().toLowerCase();
    const _entryText   = (entry.textContent || '').toLowerCase();
    if (_agentFilter && !_entryText.includes(_agentFilter.toLowerCase())) entry.style.display = 'none';
    if (_levelFilter && _levelFilter !== 'info' && !_entryText.includes(_levelFilter)) entry.style.display = 'none';
    if (_kwFilter    && !_entryText.includes(_kwFilter)) entry.style.display = 'none';

    // 限制日志条数
    while (content.children.length >= LOG_PANEL_MAX_ENTRIES) {
        content.removeChild(content.firstChild);
    }

    content.appendChild(entry);

    // 自动滚动
    if (activityState.logPanelAutoScroll) {
        const body = document.getElementById('logPanelBody');
        if (body) body.scrollTop = body.scrollHeight;
    }

    // 如果面板收起，更新 badge
    if (activityState.logPanelCollapsed) {
        activityState.logPanelNewCount++;
        const badge = document.getElementById('logPanelBadge');
        if (badge) {
            badge.textContent = activityState.logPanelNewCount > 99 ? '99+' : activityState.logPanelNewCount;
            badge.style.display = '';
        }
    }
}

function formatDateTime(input) {
    if (!input) return '-';
    const date = (input instanceof Date) ? input : new Date(
        typeof input === 'string' ? input.replace(' ', 'T') : input
    );
    if (isNaN(date.getTime())) return String(input).slice(0, 16);
    return `${pad(date.getMonth() + 1)}/${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function updateLLMStatusIndicator(status) {
    // 后端服务健康检查（每 30s）只更新「点色」表示服务可达性。
    // 文字与 connected/disconnected class 一律由 checkLLMStatus() 单一负责，
    // 这里绝不碰 .text —— 之前两套逻辑抢同一个 #llmStatus，健康检查把文字覆盖成
    // 「可用」，与 checkLLMStatus 的「LLM: xxx」互相覆盖，导致顶栏时而是 hy4、时而是可用。
    const el = document.getElementById('llmStatus');
    if (!el) return;
    const dot = el.querySelector('.dot');
    if (!dot) return;
    if (status === 'available') {
        dot.style.background = 'var(--success)';
    } else if (status === 'error') {
        dot.style.background = 'var(--error)';
    } else if (status === 'unconfigured') {
        dot.style.background = 'var(--warning)';
    } else {
        dot.style.background = 'var(--text-muted)';
    }
}

export function initWorkspaceFiles() {
    _bindRepoFileDblClick();
}

export {
    _highlightMdCode, _isPrimaryRepo, _renderFileBadge, _renderMdDocument, _repoSearchInput,
    _resolveChatFileTarget, _saveRepoPref, addLog, formatDateTime, formatTime, getFileIcon,
    initServerHealthCheck, loadRepoPage, mountModelPreview, openArtifactFile,
    openPathInExplorer, openRepoFileInTab, switchRepoBranch, switchRepoVcsTab,
    toggleGitLogPanel, viewRepoFile, renderCommitDiff,
};
