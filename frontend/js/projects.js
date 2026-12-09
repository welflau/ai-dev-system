import { STATUS_LABELS, closeModal, formatDate, openModal, showToast, toDisplayStatus } from './agents.js';
import { api, requestRaw } from './api.js';
import { _updateFullscreenProjectLabel } from './chat-panel.js';
import { bindSearchField, createRenderActions } from './dom/list-controls.js';
import { escHtml, escapeHtml } from './dom/text.js';
import { _applyChatPanelTitle, showProjectDetail, showProjectList, switchTab } from './navigation.js';
import { loadTicketList } from './requirements.js';
import { adsShell } from './shell.js';
import { projectState } from './state.js';
import { reworkTicket, startTicket } from './ticket-artifacts.js';
import { _buildOpenSpecStampMini, openTicketDrawer } from './ticket-drawer.js';
import { restoreCancelledTicket, unblockTicket } from './timeline.js';
import { formatDateTime } from './workspace-files.js';
import { ticketMenuEvents } from './ticket-trash.js';

// ==================== 面包屑 ====================

function updateBreadcrumb(items) {
    const controls = createRenderActions();
    const bc = document.getElementById('breadcrumb');
    if (!bc || !items?.length) return;
    controls.mount(bc, items.map((item, i) => {
        const text = escHtml(String(item.text ?? ''));
        if (i < items.length - 1) {
            const onClick = item.onClick || showProjectList;
            return `<a href="#" ${controls.click(event => { event.preventDefault(); onClick(); })}>${text}</a><span class="bc-sep">›</span>`;
        }
        return `<span class="bc-current">${text}</span>`;
    }).join(''));
}

// ==================== 项目列表 ====================

function _parseProjectTraitsArray(p) {
    let arr = [];
    if (Array.isArray(p?.traits)) {
        arr = p.traits.map(x => String(x || '').trim()).filter(Boolean);
    } else if (typeof p?.traits === 'string' && p.traits.trim()) {
        try {
            const parsed = JSON.parse(p.traits);
            if (Array.isArray(parsed)) arr = parsed.map(x => String(x || '').trim()).filter(Boolean);
        } catch {
            arr = p.traits.split(',').map(x => x.trim()).filter(Boolean);
        }
    }
    return arr;
}

function projectTraits(p) {
    const rawTraits = _parseProjectTraitsArray(p);
    const tSet = new Set(rawTraits.map(t => t.toLowerCase()));
    const blob = `${p?.tech_stack || ''} ${p?.description || ''} ${p?.name || ''}`.toLowerCase();
    const badges = [];
    const seen = new Set();

    const addBadge = (key, label, title) => {
        if (seen.has(key)) return;
        seen.add(key);
        badges.push({label, title});
    };

    // 1. 引擎识别 (UE / Unity / Godot / Cocos / HTML5)
    if (tSet.has('engine:ue5') || /\bue5\b|unreal\s*engine\s*5/i.test(blob)) {
        addBadge('ue', 'UE5', 'Unreal Engine 5 (engine:ue5)');
    } else if (tSet.has('engine:ue4') || /\bue4\b|unreal/i.test(blob)) {
        addBadge('ue', 'UE4', 'Unreal Engine 4 (engine:ue4)');
    }
    if (tSet.has('engine:unity') || /\bunity\b/i.test(blob)) {
        addBadge('unity', 'Unity', 'Unity Engine (engine:unity)');
    }
    if (tSet.has('engine:godot4') || tSet.has('engine:godot3') || /\bgodot\b/i.test(blob)) {
        addBadge('godot', tSet.has('engine:godot3') ? 'Godot 3' : 'Godot 4', 'Godot Engine');
    }
    if (tSet.has('engine:cocos') || /\bcocos\b/i.test(blob)) {
        addBadge('cocos', 'Cocos', 'Cocos Engine (engine:cocos)');
    }
    if ((tSet.has('engine:none') && tSet.has('platform:web')) || /html5|canvas/i.test(blob)) {
        addBadge('html5', 'HTML5', 'HTML5 / Canvas 网页端 (platform:web + engine:none)');
    }

    // 2. 框架识别 (React / Vue / Phaser / FastAPI / Django / Flask / Express)
    if (tSet.has('framework:phaser') || /\bphaser\b/i.test(blob)) {
        addBadge('phaser', 'Phaser', 'Phaser H5 游戏框架 (framework:phaser)');
    }
    if (tSet.has('framework:react') || /\breact\b/i.test(blob)) {
        addBadge('react', 'React', 'React 前端框架 (framework:react)');
    }
    if (tSet.has('framework:vue') || /\bvue\b/i.test(blob)) {
        addBadge('vue', 'Vue', 'Vue 前端框架 (framework:vue)');
    }
    if (tSet.has('framework:fastapi') || /\bfastapi\b/i.test(blob)) {
        addBadge('fastapi', 'FastAPI', 'FastAPI 后端框架 (framework:fastapi)');
    } else if (tSet.has('framework:django')) {
        addBadge('django', 'Django', 'Django (framework:django)');
    } else if (tSet.has('framework:flask')) {
        addBadge('flask', 'Flask', 'Flask (framework:flask)');
    }

    // 3. 编程语言识别 (C++ / C# / TypeScript / JavaScript / Python / Rust / Go)
    if (tSet.has('lang:cpp') || /\bc\+\+\b|\bcpp\b/i.test(blob)) {
        addBadge('cpp', 'C++', 'C++ (lang:cpp)');
    }
    if (tSet.has('lang:csharp') || /\bc#\b|\bcsharp\b/i.test(blob)) {
        addBadge('csharp', 'C#', 'C# (lang:csharp)');
    }
    if (tSet.has('lang:typescript') || /\btypescript\b/i.test(blob)) {
        addBadge('ts', 'TS', 'TypeScript (lang:typescript)');
    }
    if (tSet.has('lang:javascript') || (!tSet.has('lang:typescript') && /\bjavascript\b/i.test(blob))) {
        addBadge('js', 'JS', 'JavaScript (lang:javascript)');
    }
    if (tSet.has('lang:python') || /\bpython\b/i.test(blob)) {
        addBadge('python', 'Python', 'Python (lang:python)');
    }
    if (tSet.has('lang:rust')) {
        addBadge('rust', 'Rust', 'Rust (lang:rust)');
    }
    if (tSet.has('lang:go')) {
        addBadge('go', 'Go', 'Go (lang:go)');
    }

    // 4. 平台与形态补充 (Web / 微信 / 游戏 / 应用 / 服务 / Git)
    if (tSet.has('platform:wechat')) {
        addBadge('wechat', '微信小程序', '微信生态 (platform:wechat)');
    } else if (tSet.has('platform:web') && !seen.has('html5') && !seen.has('react') && !seen.has('vue')) {
        addBadge('web', 'Web', '网页端 (platform:web)');
    }
    if (tSet.has('category:game')) {
        addBadge('game', 'Game', '游戏项目 (category:game)');
    }
    if (tSet.has('category:video') || tSet.has('pipeline:video')) {
        addBadge('video', 'Video', 'AI 视频制片 (category:video)');
    }
    if (badges.length === 0 && tSet.has('vcs:git')) {
        addBadge('git', 'Git 仓库', 'Git 版本控制 (vcs:git)');
    }

    // 缺图时按技术类别选择本地插图，不把占位图当作项目截图。
    const art = seen.has('ue') || seen.has('unity') ? 'ridge'
        : ['phaser','godot','cocos','game'].some(k => seen.has(k)) ? 'pixel'
        : seen.has('video') ? 'comic' : seen.has('html5') || seen.has('web') ? 'race'
        : ['react','vue','fastapi','python','ts','js'].some(k => seen.has(k)) ? 'rig' : 'none';
    return { badges, art, rawTraits };
}

const libraryView = { filter: 'all', search: '', sort: 'default', expanded: new Set() };
const LIBRARY_TIMEOUT_MS = 30_000;
let libraryRows = null; // null 表示尚未成功读取；[] 才表示已确认没有项目。
let libraryPanel = null;
let libraryRequest = 0;

function initProjectLibrary(panel) {
    if (libraryPanel === panel) return;
    libraryPanel = panel;
    panel.querySelector('#libraryRetry').addEventListener('click', loadProjects);
    for (const button of panel.querySelectorAll('[data-project-filter]')) {
        button.addEventListener('click', () => {
            libraryView.filter = button.dataset.projectFilter;
            renderProjectLibrary();
        });
    }
    bindSearchField(panel.querySelector('#librarySearch'), value => {
        libraryView.search = value.trim().toLocaleLowerCase();
        renderProjectLibrary();
    });
    panel.querySelector('#librarySort').addEventListener('change', event => {
        libraryView.sort = event.target.value;
        renderProjectLibrary();
    });
}

function setLibraryFeedback(message, { busy = false, retry = false } = {}) {
    const feedback = libraryPanel.querySelector('#libraryFeedback');
    feedback.querySelector('[role="status"]').textContent = message;
    feedback.querySelector('button').hidden = !retry;
    feedback.hidden = !message;
    libraryPanel.querySelector('#projectGrid').setAttribute('aria-busy', String(busy));
}

function renderProjectCard(row, controls) {
    const { project: p, number, badges, art } = row;
    const fallback = `/static/assets/project-covers/${art}.svg`;
    const image = p.preview_image || fallback;
    const onImageError = controls.bind({error: (_event, img) => {
        if (img.getAttribute('src') !== fallback) img.src = fallback;
        else img.hidden = true;
    }});
    const chips = list => list.map(b => `<span class="project-chip" title="${escapeHtml(b.title)}">${escHtml(b.label)}</span>`).join('');
    const extra = badges.slice(2);
    const extraId = `project-more-${number}`;
    const expanded = libraryView.expanded.has(p.id);
    const toggle = extra.length ? controls.click((_event, btn) => {
        const open = btn.getAttribute('aria-expanded') !== 'true';
        if (open) libraryView.expanded.add(p.id); else libraryView.expanded.delete(p.id);
        btn.setAttribute('aria-expanded', String(open));
        btn.setAttribute('aria-label', open ? '收起其他标签' : `展开其余 ${extra.length} 个标签`);
        btn.textContent = open ? '收起' : `+${extra.length}`;
        document.getElementById(extraId).hidden = !open;
    }) : '';
    const status = p.status === 'active' ? '进行中' : p.status === 'archived' ? '已归档' : '未标注';
    return `<article class="project-card">
        <div class="project-card-cover">
            <img src="${escapeHtml(image)}" alt="" loading="lazy" decoding="async" ${onImageError}>
            <span class="project-cover-index" aria-hidden="true">P / ${String(number).padStart(2, '0')}</span>
            ${p.created_at ? `<time class="project-cover-date" datetime="${escapeHtml(p.created_at)}" title="创建时间：${escapeHtml(p.created_at)}">创建 ${formatDate(p.created_at)}</time>` : ''}
        </div>
        <div class="project-card-content">
            <h2><button type="button" class="project-open" ${controls.click(() => showProjectDetail(p.id))}>${escHtml(p.name || '未命名项目')}</button><span aria-hidden="true">↗</span></h2>
            <p class="project-summary" title="${escapeHtml(p.description || '')}">${escHtml(p.description || '暂无描述')}</p>
            <div class="project-card-footer">
                <div class="project-chips">${chips(badges.slice(0, 2))}${extra.length ? `<button type="button" class="project-more" aria-controls="${extraId}" aria-expanded="${expanded}" aria-label="${expanded ? '收起其他标签' : `展开其余 ${extra.length} 个标签`}" ${toggle}>${expanded ? '收起' : `+${extra.length}`}</button>` : ''}</div>
                <span class="project-status${p.status === 'active' ? ' is-active' : ''}">${status}</span>
            </div>
            ${extra.length ? `<div class="project-extra project-chips" id="${extraId}" ${expanded ? '' : 'hidden'}>${chips(extra)}</div>` : ''}
        </div>
    </article>`;
}

function renderProjectLibrary() {
    if (!libraryPanel) return;
    const grid = libraryPanel.querySelector('#projectGrid');
    for (const button of libraryPanel.querySelectorAll('[data-project-filter]')) {
        const f = button.dataset.projectFilter;
        button.setAttribute('aria-pressed', String(f === libraryView.filter));
        button.querySelector('span').textContent = libraryRows === null ? '—'
            : f === 'all' ? libraryRows.length : libraryRows.filter(r => r.project.status === f).length;
    }
    if (libraryRows === null) return;
    const rows = libraryRows.filter(r => (libraryView.filter === 'all' || r.project.status === libraryView.filter)
        && r.searchText.includes(libraryView.search));
    if (libraryView.sort === 'name') rows.sort((a,b) => (a.project.name || '').localeCompare(b.project.name || '', 'zh-CN', { numeric:true, sensitivity:'base' }));
    const controls = createRenderActions();
    if (rows.length) {
        controls.mount(grid, rows.map(row => renderProjectCard(row, controls)).join(''));
    } else {
        controls.mount(grid, `<div class="empty-state"><p>${libraryRows.length ? '没有符合当前筛选条件的项目。' : '还没有项目，点击「新建项目」开始吧。'}</p></div>`);
    }
}

async function loadProjects() {
    const panel = document.getElementById('globalPanel-projects');
    if (!panel) return;
    initProjectLibrary(panel);
    const request = ++libraryRequest;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), LIBRARY_TIMEOUT_MS);
    setLibraryFeedback(libraryRows === null ? '正在加载项目…' : '正在刷新项目列表…', { busy: true });
    try {
        const data = await api('/projects', { signal: controller.signal });
        if (request !== libraryRequest) return;
        const projects = data?.projects;
        if (!Array.isArray(projects)) throw new Error('未收到有效的项目列表');
        libraryRows = projects.map((project, index) => {
            const { badges, art, rawTraits } = projectTraits(project);
            const searchText = [project.name, project.description, project.tech_stack, ...rawTraits, ...badges.map(b => b.label)].join(' ').toLocaleLowerCase();
            return { project, number:index + 1, badges, art, searchText };
        });
        window._projectList = projects;  // 其他面板仍使用完整项目列表
    } catch (e) {
        if (request !== libraryRequest) return;
        const prefix = libraryRows === null ? '项目加载失败' : '刷新失败，当前显示上次加载的项目列表';
        const reason = controller.signal.aborted ? '等待项目列表超时' : e.message || '请求失败';
        setLibraryFeedback(`${prefix}：${reason}`, { retry: true });
        return;
    } finally {
        clearTimeout(timer);
    }
    renderProjectLibrary();
    setLibraryFeedback('');
}

// ==================== 创建项目 ====================

function showCreateProjectModal() {
    document.getElementById('projectName').value = '';
    document.getElementById('projectDescription').value = '';
    document.getElementById('projectTechStack').value = '';
    document.getElementById('projectGitRemote').value = '';
    document.getElementById('projectLocalPath').value = '';
    clearProjectDocs();
    openModal('createProjectModal');
}

// ==================== 新建项目 - 文档导入 ====================

/** 当前待分析的文件列表 */
let _projectDocFiles = [];

function handleDocDragOver(e) {
    e.preventDefault();
    document.getElementById('docDropZone').classList.add('drag-over');
}

function handleDocDragLeave(e) {
    document.getElementById('docDropZone').classList.remove('drag-over');
}

function handleDocDrop(e) {
    e.preventDefault();
    document.getElementById('docDropZone').classList.remove('drag-over');
    const files = Array.from(e.dataTransfer.files);
    addProjectDocFiles(files);
}

function handleDocFileSelect(e) {
    const files = Array.from(e.target.files);
    addProjectDocFiles(files);
    // 重置 input，允许重复选同一文件
    e.target.value = '';
}

function addProjectDocFiles(files) {
    const TEXT_EXTS = new Set(['.txt','.md','.markdown','.rst','.json','.yaml','.yml',
                                '.toml','.xml','.html','.htm','.csv','.log','.conf','.ini']);
    for (const f of files) {
        const ext = f.name.includes('.') ? '.' + f.name.split('.').pop().toLowerCase() : '';
        if (!TEXT_EXTS.has(ext) && ext !== '') {
            showToast(`${f.name} 格式不支持，请上传文本文档`, 'warning');
            continue;
        }
        if (_projectDocFiles.find(x => x.name === f.name && x.size === f.size)) continue; // 去重
        _projectDocFiles.push(f);
    }
    renderProjectDocList();
}

function renderProjectDocList() {
    const controls = createRenderActions();
    const listEl = document.getElementById('docFileList');
    const barEl  = document.getElementById('docAnalyzeBar');
    const btnEl  = document.getElementById('docAnalyzeBtnText');

    if (_projectDocFiles.length === 0) {
        listEl.style.display = 'none';
        barEl.style.display  = 'none';
        return;
    }

    listEl.style.display = 'flex';
    barEl.style.display  = 'flex';
    btnEl.textContent    = `✨ AI 分析 ${_projectDocFiles.length} 个文档并填写信息`;

    controls.mount(listEl, _projectDocFiles.map((f, i) => `
        <div class="doc-file-tag" title="${escHtml(f.name)}">
            <span>📄 ${escHtml(f.name)}</span>
            <span class="doc-file-tag-remove" ${controls.click(() => removeProjectDoc(i))}>×</span>
        </div>
    `).join(''));
}

function removeProjectDoc(idx) {
    _projectDocFiles.splice(idx, 1);
    renderProjectDocList();
}

function clearProjectDocs() {
    _projectDocFiles = [];
    renderProjectDocList();
    // 移除已填充徽章
    const badge = document.getElementById('docFilledBadge');
    if (badge) badge.remove();
}

async function analyzeProjectDocs() {
    if (_projectDocFiles.length === 0) return;

    const btn     = document.getElementById('docAnalyzeBtn');
    const btnText = document.getElementById('docAnalyzeBtnText');
    btn.disabled  = true;
    btnText.innerHTML = '<span class="doc-analyzing"><span class="loading-spinner"></span> AI 正在分析文档…</span>';

    try {
        const formData = new FormData();
        for (const f of _projectDocFiles) {
            formData.append('files', f);
        }

        const resp = await requestRaw('/api/projects/analyze-docs', {
            method: 'POST',
            body: formData,
        });

        if (!resp.ok) {
            const err = await resp.json().catch(() => ({ detail: resp.statusText }));
            throw new Error(err.detail || resp.statusText);
        }

        const data = await resp.json();

        // 填充到表单（仅覆盖空字段，避免覆盖用户已填写的内容）
        const nameEl  = document.getElementById('projectName');
        const descEl  = document.getElementById('projectDescription');
        const techEl  = document.getElementById('projectTechStack');

        if (!nameEl.value.trim()  && data.name)        nameEl.value  = data.name;
        if (!descEl.value.trim()  && data.description) descEl.value  = data.description;
        if (!techEl.value.trim()  && data.tech_stack)  techEl.value  = data.tech_stack;

        // 显示已填充徽章
        let badge = document.getElementById('docFilledBadge');
        if (!badge) {
            badge = document.createElement('span');
            badge.id = 'docFilledBadge';
            badge.className = 'doc-filled-badge';
            document.getElementById('docAnalyzeBar').appendChild(badge);
        }
        badge.innerHTML = `✅ 已填充项目信息`;

        showToast(`AI 已从 ${data.doc_count} 个文档提取项目信息`, 'success');
    } catch (e) {
        showToast(`分析失败: ${e.message}`, 'error');
    } finally {
        btn.disabled  = false;
        btnText.textContent = `✨ AI 重新分析文档`;
    }
}

async function createProject() {
    const name = document.getElementById('projectName').value.trim();
    const description = document.getElementById('projectDescription').value.trim();
    const tech_stack = document.getElementById('projectTechStack').value.trim();
    const git_remote_url = document.getElementById('projectGitRemote').value.trim();
    const local_repo_path = document.getElementById('projectLocalPath').value.trim();

    if (!name) {
        showToast('请输入项目名称', 'warning');
        return;
    }

    if (!git_remote_url) {
        showToast('请输入 Git 远程仓库 URL', 'warning');
        return;
    }

    try {
        const body = { name, description, tech_stack, git_remote_url };
        if (local_repo_path) {
            body.local_repo_path = local_repo_path;
        }

        const data = await api('/projects', {
            method: 'POST',
            body,
        });

        closeModal('createProjectModal');

        // 项目创建成功后，若有导入文档则上传到 docs/Design/
        const docsToUpload = [..._projectDocFiles];
        clearProjectDocs();

        if (docsToUpload.length > 0) {
            showToast(`项目「${name}」创建成功，正在保存文档到仓库…`, 'info');
            try {
                const formData = new FormData();
                for (const f of docsToUpload) {
                    formData.append('files', f);
                }
                const uploadResp = await requestRaw(`/api/projects/${data.id}/upload-docs`, {
                    method: 'POST',
                    body: formData,
                });
                if (uploadResp.ok) {
                    const uploadData = await uploadResp.json();
                    const pushNote = uploadData.push_success ? '，已推送到远程仓库' : '';
                    showToast(`${uploadData.count} 个文档已保存到 docs/Design/${pushNote}`, 'success');
                } else {
                    showToast('文档保存失败，项目已创建成功', 'warning');
                }
            } catch (e) {
                showToast('文档保存失败，项目已创建成功', 'warning');
            }
        } else {
            let message = `项目「${name}」创建成功`;
            if (data.push_success) {
                message += '，并已推送到远程仓库';
            } else {
                message += '（首次推送失败，请检查远程仓库权限）';
            }
            showToast(message, data.push_success ? 'success' : 'warning');
        }

        showProjectDetail(data.id);
    } catch (e) {
        showToast(`创建失败: ${e.message}`, 'error');
    }
}

// ==================== 导入现有工程 ====================

function showImportProjectModal() {
    // 重置表单
    document.getElementById('importProjectName').value = '';
    document.getElementById('importProjectDesc').value = '';
    document.getElementById('importTechStack').value = '';
    document.getElementById('importGitRemote').value = '';
    document.getElementById('importLocalPath').value = '';
    document.getElementById('importRepoPath').value = '';
    // v0.17 Phase D：重置探测状态
    _detectedTraits = null;
    _detectedPresetId = null;
    _detectedGitRemotes = null;

    // 默认选中远程仓库方式
    document.querySelector('input[name="importType"][value="remote"]').checked = true;
    handleImportTypeChange();

    // 隐藏检测信息
    document.getElementById('detectInfo').style.display = 'none';

    openModal('importProjectModal');
}

function handleImportTypeChange() {
    const importType = document.querySelector('input[name="importType"]:checked').value;
    const remoteForm = document.getElementById('importRemoteForm');
    const localForm = document.getElementById('importLocalForm');
    const repoPathGroup = document.getElementById('repoPathGroup');
    const repoPathInput = document.getElementById('importRepoPath');
    const repoPathHint = document.getElementById('repoPathHint');
    const selectRepoBtn = document.getElementById('selectRepoPathBtn');

    if (importType === 'remote') {
        remoteForm.style.display = 'block';
        localForm.style.display = 'none';
        // 远程仓库模式：本地仓库路径可选，可编辑
        repoPathGroup.style.display = 'block';
        repoPathInput.removeAttribute('readonly');
        repoPathInput.placeholder = '留空则自动克隆到 backend/projects/{project_id}/';
        repoPathHint.textContent = '可选：指定本地 Git 仓库的绝对路径';
        selectRepoBtn.style.display = 'flex';
        if (document.getElementById('importLocalPath').value) {
            repoPathInput.value = '';
        }
    } else {
        remoteForm.style.display = 'none';
        localForm.style.display = 'block';
        // 本地文件夹模式：本地仓库路径自动填充到选择框
        repoPathGroup.style.display = 'block';
        repoPathInput.removeAttribute('readonly');
        repoPathInput.placeholder = '留空则使用选中的本地文件夹路径';
        repoPathHint.textContent = '留空则自动使用本地文件夹路径作为仓库路径';
        selectRepoBtn.style.display = 'flex';
        // 清空之前的远程仓库配置的路径
        if (repoPathInput.value && !document.getElementById('importLocalPath').value) {
            repoPathInput.value = '';
        }
    }
}

/** v0.17 Phase D：检测本地项目信息 + traits 候选 */
let _detectedTraits = null;      // 最近一次探测到的 traits（供 importProject 提交时用）
let _detectedPresetId = null;
let _detectedGitRemotes = null;  // 探测到的多 remote 列表 [{name, url}, ...]

async function detectLocalProjectInfo() {
    const localPath = document.getElementById('importLocalPath').value.trim();
    if (!localPath) {
        showToast('请先选择本地文件夹', 'warning');
        return;
    }

    try {
        const data = await api('/projects/detect-local', {
            method: 'POST',
            body: { local_path: localPath },
        });

        // 填充检测到的信息
        if (data.project_name) {
            document.getElementById('importProjectName').value = data.project_name;
        }
        if (data.git_remote_url) {
            document.getElementById('importGitRemote').value = data.git_remote_url;
        }
        // 保存多 remote 列表（提交时带上，导入后仓库配置里直接显示所有 remote）
        _detectedGitRemotes = (data.git_remotes && data.git_remotes.length > 1) ? data.git_remotes : null;
        if (data.description) {
            document.getElementById('importProjectDesc').value = data.description;
        }
        if (data.tech_stack) {
            document.getElementById('importTechStack').value = data.tech_stack;
        }

        // 自动填充本地仓库路径
        document.getElementById('importRepoPath').value = localPath;

        // 保存 traits 数据（用户点"导入"时提交）
        _detectedTraits = (data.detected_traits || []).map(t => t.trait);
        _detectedPresetId = data.suggested_preset || null;

        // 渲染 detectInfo 内容（含 traits 证据 + preset 建议）
        const detectInfoContent = document.getElementById('detectInfoContent');
        const traitsArr = data.detected_traits || [];
        const warningsArr = data.trait_warnings || [];

        const remotesArr = data.git_remotes || [];
        let html = `
            <div style="margin:6px 0; font-size:13px;">
                <strong>基础信息：</strong>
                ${data.project_name ? `项目名=${escapeHtml(data.project_name)}` : ''}
                ${data.tech_stack ? `· 技术栈=${escapeHtml(data.tech_stack)}` : ''}
                ${data.is_git_repo ? '· Git 仓库 ✓' : ''}
            </div>
            ${remotesArr.length > 1 ? `
            <div style="margin:6px 0; font-size:12px; color:var(--accent);">
                🔗 检测到 ${remotesArr.length} 个 Remote：${remotesArr.map(r => `<code>${escapeHtml(r.name)}</code>`).join(' · ')}
                （将全部导入，push 默认为 <code>origin</code>）
            </div>` : ''}
        `;

        if (traitsArr.length) {
            html += `
                <div style="margin-top:10px; padding-top:8px; border-top:1px solid var(--border);">
                    <div style="font-weight:600; color:var(--primary-light); margin-bottom:6px;">
                        🏷 探测到的 Traits（${traitsArr.length}）
                        ${data.suggested_preset ? `<span style="font-weight:400; color:var(--text-muted); font-size:11px; margin-left:8px;">推荐 preset: <code>${escapeHtml(data.suggested_preset)}</code> (匹配度 ${data.preset_match_score})</span>` : ''}
                    </div>
                    ${traitsArr.map(t => `
                        <div style="display:flex; align-items:flex-start; margin-bottom:4px; gap:8px; font-size:12px;">
                            <code class="mcp-tool-tag" style="background:rgba(163,113,247,0.1); border-color:rgba(163,113,247,0.4); min-width:max-content;">${escapeHtml(t.trait)}</code>
                            <span style="color:var(--text-muted); font-size:11px;">conf ${t.confidence.toFixed(2)}</span>
                            <span style="color:var(--text-muted); font-size:11px;">— ${escapeHtml(t.evidence)}</span>
                        </div>
                    `).join('')}
                </div>
            `;
        } else {
            html += `<div style="margin-top:8px; color:var(--text-muted); font-size:12px;">（未探测到 traits，导入后请进入项目设置手动补充）</div>`;
        }

        if (warningsArr.length) {
            html += `
                <div style="margin-top:10px; color:var(--warning); font-size:11px;">
                    ⚠️ ${warningsArr.map(w => escapeHtml(w)).join('；')}
                </div>
            `;
        }

        detectInfoContent.innerHTML = html;
        document.getElementById('detectInfo').style.display = 'block';

        showToast('项目信息检测成功', 'success');
    } catch (e) {
        _detectedTraits = null;
        _detectedPresetId = null;
        _detectedGitRemotes = null;
        showToast(`检测失败: ${e.message}`, 'error');
    }
}

async function importProject() {
    const importType = document.querySelector('input[name="importType"]:checked').value;
    const name = document.getElementById('importProjectName').value.trim();
    const description = document.getElementById('importProjectDesc').value.trim();
    const tech_stack = document.getElementById('importTechStack').value.trim();
    const local_repo_path = document.getElementById('importRepoPath').value.trim();

    if (!name) {
        showToast('请输入项目名称', 'warning');
        return;
    }

    let git_remote_url = '';
    if (importType === 'remote') {
        git_remote_url = document.getElementById('importGitRemote').value.trim();
        if (!git_remote_url) {
            showToast('请输入 Git 远程仓库 URL', 'warning');
            return;
        }
    } else {
        // 本地导入，检测或手动填写 Git URL
        git_remote_url = document.getElementById('importGitRemote').value.trim();
        const localPath = document.getElementById('importLocalPath').value.trim();
        if (!localPath) {
            showToast('请选择本地文件夹', 'warning');
            return;
        }
        if (!git_remote_url) {
            showToast('请填写 Git 远程仓库 URL（或选择包含 .git 的文件夹自动检测）', 'warning');
            return;
        }
        // 如果没有指定 repo_path，使用选中的本地路径
        if (!local_repo_path) {
            document.getElementById('importRepoPath').value = localPath;
        }
    }

    try {
        const body = { name, description, tech_stack, git_remote_url };
        if (local_repo_path) {
            body.local_repo_path = local_repo_path;
        }
        // v0.17 Phase D：带上探测到的 traits / preset（若用户没跑 detect，这些为 null）
        if (_detectedTraits && _detectedTraits.length) {
            body.traits = _detectedTraits;
        }
        if (_detectedPresetId) {
            body.preset_id = _detectedPresetId;
        }
        // 多 remote：探测到 >1 个时带上完整列表
        if (_detectedGitRemotes && _detectedGitRemotes.length > 1) {
            body.git_remotes = _detectedGitRemotes;
        }

        const data = await api('/projects', {
            method: 'POST',
            body,
        });

        closeModal('importProjectModal');

        let message = `项目「${name}」导入成功`;
        if (data.push_success) {
            message += '，并已推送到远程仓库';
        } else {
            message += '（首次推送失败，请检查远程仓库权限）';
        }
        showToast(message, data.push_success ? 'success' : 'warning');

        showProjectDetail(data.id);
    } catch (e) {
        showToast(`导入失败: ${e.message}`, 'error');
    }
}

function selectImportLocalPath() {
    // 使用 prompt 让用户输入完整路径（浏览器安全限制无法直接获取文件夹绝对路径）
    const path = prompt('请输入本地文件夹的完整路径（如 D:/MyProject）:');
    if (path) {
        document.getElementById('importLocalPath').value = path;
        // 自动检测项目信息
        detectLocalProjectInfo();
    }
}

function selectImportRepoPath() {
    // 使用 prompt 让用户输入完整路径（浏览器安全限制无法直接获取文件夹绝对路径）
    const path = prompt('请输入本地仓库的完整路径（如 D:/MyProject）:');
    if (path) {
        document.getElementById('importRepoPath').value = path;
    }
}

// ==================== 项目详情 ====================

async function loadProjectDetail() {
    const id = projectState.currentProjectId;
    if (!id) return;
    try {
        const data = await api(`/projects/${id}`);
        if (id !== projectState.currentProjectId) return;
        // 兼容 {…project字段} 与 { project: {…} }
        projectState.currentProject = data?.project || data;
        const name = projectState.currentProject?.name || data?.name || projectState.currentProjectId.slice(0, 12);
        const nameEl = document.getElementById('sidebarProjectName');
        if (nameEl) nameEl.textContent = name;
        updateBreadcrumb([
            { text: '项目列表', onClick: showProjectList },
            { text: name },
        ]);
        // 项目数据加载完成后更新聊天面板标题（此时 currentProject 已有值）
        _applyChatPanelTitle();
        _updateFullscreenProjectLabel();
        // 加载默认 tab。仅当用户还停在默认页（看板、没开文档 Tab）时才切——
        // 这个 API 往返期间用户多半已经点了别的栏目（比如直奔外部会话），
        // 项目数据这时候才回来，不该把人从那拽回看板。
        try {
            const st = (typeof adsShell !== 'undefined') ? adsShell.getState() : null;
            const userNavigatedAway = !!st && (st.currentPage !== 'board' || !!st.mainActiveId);
            if (!userNavigatedAway) switchTab('board');
        } catch {
            switchTab('board');
        }
        loadRequirementFilter();
    } catch (e) {
        if (id !== projectState.currentProjectId) return;
        console.error('loadProjectDetail failed:', e);
        updateBreadcrumb([
            { text: '项目列表', onClick: showProjectList },
            { text: '加载失败' },
        ]);
        showToast(`加载项目失败: ${e.message}`, 'error');
    }
}

// ==================== 需求筛选器 ====================

async function loadRequirementFilter() {
    if (!projectState.currentProjectId) return;
    try {
        const data = await api(`/projects/${projectState.currentProjectId}/requirements`);
        const select = document.getElementById('filterRequirement');
        select.innerHTML = '<option value="">全部需求</option>';
        (data.requirements || []).forEach(r => {
            select.innerHTML += `<option value="${r.id}">${escHtml(r.title)}</option>`;
        });
    } catch {}
}

// ==================== 看板 ====================

async function refreshBoard() {
    const controls = createRenderActions();
    if (!projectState.currentProjectId) return;
    const pid = projectState.currentProjectId;
    const reqFilter = document.getElementById('filterRequirement')?.value || '';

    try {
        let url = `/projects/${projectState.currentProjectId}/board`;
        if (reqFilter) url += `?requirement_id=${reqFilter}`;
        const data = await api(url);
        if (pid !== projectState.currentProjectId) return;
        const board = data.board || {};

        const columns = ['pending', 'in_progress', 'in_review', 'done', 'blocked', 'cancelled'];
        // waiting_subtasks 工单合并到 pending 列（附角标区分）
        if (board['waiting_subtasks']) {
            board['pending'] = [...(board['pending'] || []), ...board['waiting_subtasks']];
        }
        const activity = boardCardActivity(columns.flatMap(col => board[col] || []));
        // 构建依赖图（upstreamId → [直接下游 id]），供拖拽时同步高亮级联下游。
        // board API 返回 SELECT * 全字段，dependencies 直接可用，无需异步查询。
        _boardDownstreamMap = {};
        columns.forEach(col => (board[col] || []).forEach(t => {
            let deps = [];
            try { deps = JSON.parse(t.dependencies || '[]'); } catch {}
            (Array.isArray(deps) ? deps : []).forEach(dep => {
                (_boardDownstreamMap[dep] = _boardDownstreamMap[dep] || []).push(t.id);
            });
        }));
        columns.forEach(col => {
            const tickets = board[col] || [];
            const body = document.getElementById(`col-${col}`);
            const count = document.getElementById(`count-${col}`);
            if (count) count.textContent = tickets.length;

            if (!body) return;

            if (tickets.length === 0) {
                body.innerHTML = '<div class="empty-state"><p style="font-size:12px; padding:16px 0;">暂无工单</p></div>';
                return;
            }
            controls.mount(body, tickets.map(t => renderTicketCard(t, controls, activity.get(t.id))).join(''));
        });
    } catch (e) {
        showToast(`看板加载失败: ${e.message}`, 'error');
    }
}

// 各列共用一个标尺；即使项目搁置已久，也能找出最后动过的工单。
function boardCardActivity(tickets) {
    const byId = new Map();
    const times = new Set();
    for (const t of tickets) {
        const time = [t.updated_at, t.completed_at, t.started_at, t.created_at]
            .filter(Boolean).map(raw => Date.parse(raw.replace(' ', 'T'))).find(Number.isFinite);
        byId.set(t.id, { time, strength: 0 });
        if (time !== undefined) times.add(time);
    }
    const sorted = [...times].sort((a, b) => b - a);
    const strengths = new Map(sorted.map((time, rank) => {
        const daysBehind = (sorted[0] - time) / 86400000;
        return [time, Math.round(100 / (1 + rank / 3 + daysBehind / 4))];
    }));
    for (const item of byId.values()) item.strength = strengths.get(item.time) ?? 0;
    return byId;
}

function renderTicketCard(t, controls, activity) {
    // 判断卡片状态样式
    let cardClass = 'ticket-card';
    const _ds = toDisplayStatus(t.status);
    if (_ds === 'blocked')     cardClass += ' rejected';
    else if (_ds === 'in_progress') cardClass += ' running';
    else if (_ds === 'done')        cardClass += ' done';
    else if (_ds === 'cancelled')   cardClass += ' rejected';
    if (t.status === 'waiting_subtasks') cardClass += ' waiting-subtasks';

    const priorityLabel = {1: 'P1', 2: 'P2', 3: 'P3', 4: 'P4', 5: 'P5'};
    const pLabel = priorityLabel[t.priority] || `P${t.priority}`;

    // blocked 工单显示🚧 角标
    const blockedBadge = t.status === 'blocked'
        ? ' <span class="ticket-status-badge error" title="工单已卡住，点进去看诊断">🚧</span>'
        : '';
    const cancelledBadge = t.status === 'cancelled'
        ? ' <span class="ticket-status-badge" title="已取消，点进去可看时间轴" style="opacity:.8;">⊗</span>'
        : '';

    // waiting_subtasks 显示⏳ 进度角标（done/total）
    let waitingBadge = '';
    if (t.status === 'waiting_subtasks') {
        const total = t.child_total ?? 0;
        const done  = t.child_done  ?? 0;
        const prog  = total > 0 ? ` ${done}/${total}` : '';
        const allDone = total > 0 && done === total;
        waitingBadge = ` <span class="ticket-status-badge ${allDone ? 'success' : 'warning'}"
            title="等待子任务：${done} 完成 / ${total} 总计">⏳${prog}</span>`;
    }
    const subtaskBadge = t.parent_ticket_id
        ? ` <span class="ticket-status-badge subtask-badge" title="子任务，父: #${(t.parent_ticket_id||'').slice(-6)}">↳ 子任务</span>`
        : '';

    // 所有工单状态选项（精简为 7 个展示状态，写入真实值）
    const allStatuses = [
        { value: 'pending',      label: '○ 待规划' },
        { value: 'todo',         label: '○ 待办' },
        { value: 'in_progress',  label: '● 进行中' },
        { value: 'in_review',    label: '◑ 审核中' },
        { value: 'done',         label: '✓ 已完成' },
        { value: 'blocked',      label: '⊘ 已阻塞' },
        { value: 'cancelled',    label: '⊗ 已取消' },
    ];
    // 当前展示状态（细粒度 → 简化）
    const curDisplay = toDisplayStatus(t.status);
    const statusOptions = allStatuses.map(s =>
        `<option value="${s.value}" ${curDisplay === s.value ? 'selected' : ''}>${s.label}</option>`
    ).join('');


    return `
        <div class="${cardClass}${t.type === 'bug' ? ' bug-ticket' : ''}${t.parent_ticket_id ? ' child-ticket' : ''}" style="--ticket-recency:${activity.strength}%;" draggable="true" data-ticket-card-id="${escapeHtml(t.id)}"
             tabindex="0" aria-haspopup="menu" ${controls.bind({...ticketMenuEvents(t.project_id, t), dragstart: event => boardDragStart(event, t.id, t.status),
                             dragend: boardDragEnd, click: () => openTicketDrawer(t.id)})}>
            <div class="ticket-title">${t.type === 'bug' ? '<span class="bug-label">BUG</span>' : ''}${escHtml(t.title)}${blockedBadge}${cancelledBadge}${waitingBadge}${subtaskBadge}${t.has_error ? ' <span class="ticket-status-badge error" title="测试失败或被拒绝">✗</span>' : t.has_warning ? ' <span class="ticket-status-badge warning" title="测试有警告">⚠</span>' : ''}</div>
            <div class="ticket-meta">
                ${t.module ? `<span class="tag tag-module">${escHtml(t.module)}</span>` : ''}
                <span class="tag tag-type${t.type === 'bug' ? ' tag-bug' : ''}">${escHtml(t.type || 'feature')}</span>
                <span class="tag tag-priority-${t.priority}">${pLabel}</span>
                ${t.assigned_agent ? `<span class="tag tag-agent">${escHtml(t.assigned_agent)}</span>` : ''}
                ${t.openspec_stage ? _buildOpenSpecStampMini(t.openspec_stage, t.openspec_action) : ''}
            </div>
            <div class="ticket-card-time-row">
                ${_ticketCardTimeHtml(t, activity.time)}
                ${t.estimated_hours ? `<span>${t.estimated_hours}h</span>` : ''}
            </div>
            <div class="ticket-footer">
                <select class="status-select" ${controls.bind({
                    click: event => event.stopPropagation(),
                    change: (_event, node) => updateTicketStatus(t.id, node.value, node),
                })}>
                    ${statusOptions}
                </select>
                ${t.status !== curDisplay ? `<span style="font-size:10px;color:var(--text-muted);opacity:.7;" title="当前阶段">${escHtml(STATUS_LABELS[t.status] || t.status)}</span>` : ''}
            </div>
        </div>`;
}

function _ticketCardTimeHtml(t, time) {
    const created = t.created_at;
    const updated = t.updated_at;
    const started = t.started_at;
    const completed = t.completed_at;
    if (time === undefined) return '';
    const bits = [];
    if (created) bits.push(`创建 ${formatDateTime(created)}`);
    if (started) bits.push(`开始 ${formatDateTime(started)}`);
    if (updated && updated !== created) bits.push(`更新 ${formatDateTime(updated)}`);
    if (completed) bits.push(`完成 ${formatDateTime(completed)}`);
    return `<span class="ticket-card-time" title="${escHtml(bits.join(' · '))} · 最近更新的工单边线更醒目">${escHtml(formatDateTime(new Date(time)))}</span>`;
}

// ==================== 工单状态编辑 ====================

async function updateTicketStatus(ticketId, newStatus, selectEl) {
    if (!projectState.currentProjectId) return;
    try {
        const res = await api(`/projects/${projectState.currentProjectId}/tickets/${ticketId}/status`, {
            method: 'PATCH',
            body: { status: newStatus },
        });
        showToast(`状态已更新: ${res.status_label}`, 'success');
        setTimeout(() => { refreshBoard(); loadTicketList(); }, 500);
    } catch (e) {
        showToast(`状态更新失败: ${e.message}`, 'error');
        refreshBoard();
        loadTicketList();
    }
}

// ==================== 看板拖拽 ====================

let _boardDrag = null;            // { ticketId, status }
let _boardDownstreamMap = {};     // upstreamTicketId → [直接下游 id]，refreshBoard 时重建

/** 从依赖图递归收集所有（直接+间接）下游工单 id */
function _collectDownstreamIds(ticketId) {
    const seen = new Set([ticketId]);
    const queue = [ticketId];
    const result = [];
    while (queue.length) {
        const cur = queue.shift();
        for (const d of (_boardDownstreamMap[cur] || [])) {
            if (!seen.has(d)) {
                seen.add(d);
                result.push(d);
                queue.push(d);
            }
        }
    }
    return result;
}

function boardDragStart(event, ticketId, status) {
    _boardDrag = { ticketId, status };
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('text/plain', ticketId);
    // 高亮所有下游卡片：拖动过程中就直观看到「打回会级联哪些单」
    _collectDownstreamIds(ticketId).forEach(id => {
        document.querySelector(`[data-ticket-card-id="${CSS.escape(id)}"]`)
            ?.classList.add('cascade-highlight');
    });
}

/** 拖拽结束（drop / 取消 / ESC 均触发）——清除下游高亮 */
function boardDragEnd() {
    _boardDrag = null;
    document.querySelectorAll('.cascade-highlight')
        .forEach(el => el.classList.remove('cascade-highlight'));
}

/** 判断某工单能否从当前状态拖到目标列（与 boardDrop 的转换规则保持一致） */
function _canBoardDrop(status, targetCol) {
    if (targetCol === toDisplayStatus(status)) return false;  // 拖回原列，无意义
    // 只有「进行中」列是合法落点：拖到 = 触发执行/打回/解阻塞/恢复
    return targetCol === 'in_progress';
}

function boardDragOver(event) {
    // 拖动过程中就判断合法性：不合法则不 preventDefault，浏览器显示「禁止」光标
    if (!_boardDrag) return;
    const targetCol = event.currentTarget?.dataset?.status || '';
    if (_canBoardDrop(_boardDrag.status, targetCol)) {
        event.preventDefault();
        event.dataTransfer.dropEffect = 'move';
    }
}

async function boardDrop(event, targetCol) {
    event.preventDefault();
    if (!_boardDrag) return;
    const { ticketId, status } = _boardDrag;
    _boardDrag = null;

    if (targetCol !== 'in_progress') {
        showToast('拖拽仅支持落到「进行中」列（触发执行/打回）', 'info');
        return;
    }
    if (targetCol === toDisplayStatus(status)) {
        showToast('工单已在该列', 'info');
        return;
    }

    // 已完成类 → 进行中 = 打回重做（走 reworkTicket：级联确认 + reject）
    if (['deployed', 'testing_done', 'done', 'completed'].includes(status)) {
        reworkTicket(ticketId);
        return;
    }
    // blocked → 进行中 = 解除阻塞恢复执行
    if (status === 'blocked') {
        unblockTicket(ticketId);
        return;
    }
    // cancelled → 进行中 = 恢复
    if (status === 'cancelled') {
        restoreCancelledTicket(ticketId);
        return;
    }
    // pending/todo → 进行中 = 启动
    if (status === 'pending' || status === 'todo') {
        startTicket(ticketId);
        return;
    }
    // 验收/测试打回（等返工）→ 已在返工队列，orchestrator 会自动派 rework
    if (['acceptance_rejected', 'testing_failed'].includes(status)) {
        showToast('该工单已打回，在返工队列中等待自动执行', 'info');
        return;
    }
    // 其余（development_in_progress 等）→ 已在执行中
    showToast('该工单已在执行中，无需拖拽', 'info');
}

export {
    analyzeProjectDocs,
    boardDragOver,
    boardDrop,
    clearProjectDocs,
    createProject,
    handleDocDragLeave,
    handleDocDragOver,
    handleDocDrop,
    handleDocFileSelect,
    handleImportTypeChange,
    importProject,
    loadProjectDetail,
    loadProjects,
    loadRequirementFilter,
    refreshBoard,
    selectImportLocalPath,
    selectImportRepoPath,
    showCreateProjectModal,
    showImportProjectModal,
    updateBreadcrumb,
    updateTicketStatus,
};
