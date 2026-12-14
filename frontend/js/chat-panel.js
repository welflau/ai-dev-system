import { API, _persistChatWorkspace } from '../app.js';
import { clearLogPanel, loadLogPanelHistory, showToast } from './agents.js';
import { api, requestRaw } from './api.js';
import { _buildChatBubbleToolbarHtml, appendChatBubble, createThinkingContext } from './chat-compose.js';
import {
    _chatFileTabId, _collectChatPathHints, _isClickableFilePath, _normalizeChatFilePath,
    _stripPathNoise, formatAssistantChatContent, formatChatContent, generatedToolImages, openChatImageViewer, openKnowledgeDocFromChat,
    openRepoFileFromChat,
} from './chat-files.js';
import {
    _chatSessionTitles, _sessionApiBase, _sessionDisplayTitle, _updateChatPanelSessionTitle,
    loadAllTicketConversations, loadChatHistory, loadGroupChat,
} from './chat-sessions.js';
import { _cliSessionAdoptTurnId } from './chat-thinking.js';
import { syncChatSessionInfo } from './chat-session-info.js';
import { setTracePanelOpen } from './chat-tool-groups.js';
import { _restoreChatScroll, _snapshotChatScroll, autoResizeChatInput, scrollChatToBottom } from './commands.js';
import { createRenderActions, uiNode } from './dom/list-controls.js';
import { bindSidePanelResizer } from './dom/side-panel-resizer.js';
import { escHtml, escapeHtml } from './dom/text.js';
import { _applyGroupBoardPlacement, _syncGroupBoardPlacement } from './group-chat.js';
import { _buildAssistantAvatar, _msgLlmMeta } from './model-settings.js';
import {
    _applyChatPanelTitle, _chatMessagesHasContent, _clearChatPanelSessionTitle,
    _markChatRendered, _reloadChatForCurrentMode, _updateChatPanelForContext, showProjectDetail,
    showProjectList,
} from './navigation.js';
import { startGlobalLogPolling } from './observability.js';
import { adsShell } from './shell.js';
import { connectSSE, disconnectSSE } from './sse.js';
import { chatState, projectState, repoState, ticketState } from './state.js';
import { closeDrawer, toggleTicketFullscreen } from './ticket-artifacts.js';
import { _extractArgsHint } from './tool-labels.js';
import { _isPrimaryRepo, formatTime } from './workspace-files.js';

// ==================== 聊天面板 ====================

           // 'global' | 'job'

               // 全局聊天历史 [{role, content}]
     // Job 模式选中的工单 ID
    // Job 模式选中的工单标题

  // 流式回复进行中收到的 MCP 卡片，流结束后追加

// session 前缀：每次页面加载唯一，防止 localStorage 恢复的旧卡片 ID 与新卡片冲突
const _SESSION_PREFIX = Date.now().toString(36);
function _nextCardId(prefix) { return `${_SESSION_PREFIX}_${prefix}_${++chatState.cardSeq}`; }
         // 待发送的图片 base64 data URL 列表
           // 待发送的文档 [{filename, text, chars}]
             // 已发出的附件 filename → {text, path, kbId}，气泡芯片点开用

// ---- 图片粘贴支持（用事件委托，避免 SPA 动态渲染导致绑定失败）----


function handleChatImagePaste(e) {
    const items = e.clipboardData?.items;
    if (!items) return;
    let hasImage = false;
    for (const item of items) {
        if (item.type.startsWith('image/')) {
            hasImage = true;
            e.preventDefault(); // 尽早阻止，防止文件名出现在文本框
            const file = item.getAsFile();
            if (!file) continue;
            const reader = new FileReader();
            reader.onload = (ev) => {
                chatState.chatPendingImages.push(ev.target.result);
                renderChatImagePreviews();
            };
            reader.readAsDataURL(file);
        }
    }
}

function _updateChatAttachBadge() {
    const badge = document.getElementById('chatAttachBadge');
    const btn = document.getElementById('chatAttachBtn');
    const total = (chatState.chatPendingImages ? chatState.chatPendingImages.length : 0)
        + (chatState.chatPendingDocs ? chatState.chatPendingDocs.length : 0);
    if (badge) {
        if (total > 0) {
            badge.textContent = String(total);
            badge.style.display = 'inline-flex';
        } else {
            badge.textContent = '0';
            badge.style.display = 'none';
        }
    }
    if (btn) {
        btn.classList.toggle('has-attachments', total > 0);
    }
}

function renderChatImagePreviews() {
    const controls = createRenderActions();
    const container = document.getElementById('chatImagePreviews');
    _updateChatAttachBadge();
    if (!container) return;
    if (chatState.chatPendingImages.length === 0) {
        container.innerHTML = '';
        container.style.display = 'none';
        return;
    }
    container.style.display = 'flex';
    controls.mount(container, chatState.chatPendingImages.map((src, i) => `
        <div class="chat-img-thumb" title="点击预览图片">
            <img src="${src}" alt="图片${i+1}" ${controls.click((_event, node) => openChatImageViewer(node.src))}>
            <button type="button" class="chat-img-remove" ${controls.click(event => { event.stopPropagation(); removeChatImage(i); })} title="移除图片">✕</button>
        </div>
    `).join(''));
}

function removeChatImage(index) {
    chatState.chatPendingImages.splice(index, 1);
    renderChatImagePreviews();
}

// ---- 附件上传 ----

function openFileAttachment() {
    const input = document.getElementById('chatFileInput');
    if (input) input.click();
}

function handleFileInputChange(e) {
    const files = e.target.files;
    if (files && files.length > 0) {
        handleFileAttachment(files);
    }
    // 清空 value，允许重复选同一文件
    e.target.value = '';
}

const _ADS_ASSET_MIME = 'application/x-ads-asset';

function _extractDragPayload(target) {
    if (!target || !target.closest) return null;
    const img = target.closest('img');
    if (img && img.src && !img.closest('#chatImagePreviews, .chat-msg-avatar')) {
        return { kind: 'image', src: img.getAttribute('src') || img.src };
    }
    const imgHolder = target.closest('[data-img-src]');
    if (imgHolder && imgHolder.dataset.imgSrc) {
        return { kind: 'image', src: imgHolder.dataset.imgSrc };
    }
    const kbEl = target.closest('[data-kb-id], [data-kb-ref], .chat-kb-link');
    if (kbEl) {
        const id = kbEl.dataset.kbId || '';
        const ref = kbEl.dataset.kbRef || '';
        if (id || ref) {
            return { kind: 'kb', id, ref, title: (kbEl.dataset.kbTitle || kbEl.textContent || '').trim() };
        }
    }
    const fileEl = target.closest('[data-file-path], .tree-item.tree-file, .main-ws-tree-item.file, .chat-file-link, .err-file-link, .chat-code-ref-file, .code-card-repo-btn, .artifact-badge, .es-fc-row, .es-fc-jump, .chat-file-tab, .main-ws-tab, .action-link');
    if (fileEl) {
        const path = fileEl.dataset.filePath || fileEl.dataset.path || '';
        if (path) {
            let repoKey = fileEl.dataset.repoKey || '';
            let branch = fileEl.dataset.branch || '';
            if (!repoKey) {
                const wsList = fileEl.closest('#mainWsTreeList');
                if (wsList && wsList.dataset.repoKey) repoKey = wsList.dataset.repoKey;
                else if (fileEl.closest('#repoTree') && typeof _isPrimaryRepo === 'function' && !_isPrimaryRepo()) {
                    repoKey = (typeof repoState.repoCurrentKey !== 'undefined' ? repoState.repoCurrentKey : '') || '';
                }
            }
            if (!branch && fileEl.closest('#repoTree')) {
                branch = document.getElementById('repoBranchSelect')?.value || '';
            }
            return { kind: 'file', path, repoKey, branch };
        }
    }
    return null;
}



function _addPendingChatImage(dataUrl) {
    if (!dataUrl) return;
    if (!chatState.chatPendingImages.includes(dataUrl)) {
        chatState.chatPendingImages.push(dataUrl);
    }
    renderChatImagePreviews();
}

function _addPendingChatDoc(filename, text, opts = {}) {
    const raw = String(filename || 'file').replace(/\\/g, '/');
    const name = raw.split('/').pop() || 'file';
    const content = String(text || '');
    const path = opts.path || (raw.includes('/') ? raw : '');
    const kbId = opts.kbId || '';
    const existing = chatState.chatPendingDocs.findIndex(d =>
        (path && d.path === path) || (kbId && d.kbId === kbId) || (d.filename === name && d.text === content)
    );
    if (existing === -1) {
        chatState.chatPendingDocs.push({ filename: name, text: content, chars: content.length, path, kbId });
    } else {
        chatState.chatPendingDocs[existing] = { filename: name, text: content, chars: content.length, path, kbId };
    }
    renderChatDocPreviews();
    const input = document.getElementById('chatInput');
    if (input) input.focus();
}

function _insertChatFileRef(label) {
    const clean = String(label || '').trim();
    if (!clean) return;
    const input = document.getElementById('chatInput');
    if (!input) return;
    const token = clean.includes('`') ? clean : `\`${clean}\``;
    const cur = input.value || '';
    if (!cur.includes(token)) {
        input.value = cur ? `${cur.replace(/\s+$/, '')} ${token} ` : `${token} `;
    }
    input.focus();
    if (typeof autoResizeChatInput === 'function') autoResizeChatInput();
}

async function _attachDraggedImage(src, opts = {}) {
    const url = String(src || '').trim();
    if (!url) return false;
    if (url.startsWith('data:image/')) {
        _addPendingChatImage(url);
        return true;
    }
    try {
        const resp = await requestRaw(url);
        if (!resp.ok) throw new Error(resp.statusText || 'HTTP ' + resp.status);
        const blob = await resp.blob();
        const dataUrl = await new Promise((resolve, reject) => {
            const r = new FileReader();
            r.onload = () => resolve(r.result);
            r.onerror = () => reject(new Error('读取图片失败'));
            r.readAsDataURL(blob);
        });
        _addPendingChatImage(dataUrl);
        return true;
    } catch (e) {
        if (!opts.silent) {
            showToast(`引用图片失败: ${e.message || e}`, 'error');
        }
        return false;
    }
}

async function _attachDraggedKb(payload) {
    try {
        let doc = null;
        let hitId = payload.id || '';
        if (payload.id) {
            doc = await api(`/knowledge/index/${encodeURIComponent(payload.id)}`);
        } else if (payload.ref) {
            const q = projectState.currentProjectId ? `?project_id=${encodeURIComponent(projectState.currentProjectId)}` : '';
            const list = await api(`/knowledge/index${q}`);
            const docs = (list && list.documents) || [];
            const want = payload.ref.toLowerCase();
            const hit = docs.find(d => String(d.filename || '').toLowerCase() === want
                || String(d.display_name || '').toLowerCase() === want);
            if (hit && hit.id != null) {
                hitId = String(hit.id);
                doc = await api(`/knowledge/index/${hit.id}`);
            }
        }
        if (doc && doc.content) {
            const name = doc.filename || doc.display_name || payload.title || `kb-${hitId || 'doc'}.md`;
            _addPendingChatDoc(name, doc.content, { kbId: hitId || String(doc.id || '') });
            return true;
        }
    } catch (e) {
        showToast(`引用知识库失败: ${e.message || e}`, 'error');
        return false;
    }
    _addPendingChatDoc(payload.title || payload.ref || `ads-kb:${payload.id}.md`, '', { kbId: payload.id || payload.ref || '' });
    return true;
}

async function _attachDraggedFile(payload) {
    const rawPath = String(payload.path || '').trim();
    if (!rawPath) return false;
    const ext = (rawPath.split('.').pop() || '').toLowerCase();
    const isImg = /^(png|jpg|jpeg|gif|webp|bmp|svg|ico)$/.test(ext);

    // 已经打开的全局右侧文件标签：直接复用内存里的内容
    const openTab = (typeof chatState.chatFileTabs !== 'undefined' ? chatState.chatFileTabs : []).find(t =>
        t.loaded && (t.path === rawPath || t.loaded.path === rawPath || t.id === _chatFileTabId(rawPath))
    );
    if (openTab && openTab.loaded) {
        if (openTab.loaded.kind === 'image' && openTab.loaded.path) {
            return await _attachDraggedImage('/api/local-file?path=' + encodeURIComponent(openTab.loaded.path));
        }
        if (openTab.loaded.kind === 'text') {
            _addPendingChatDoc(openTab.loaded.filename || rawPath, openTab.loaded.content || '', { path: openTab.loaded.path || rawPath });
            return true;
        }
    }

    // 绝对路径图片：直接走 /api/local-file
    if (isImg && /^[a-zA-Z]:[\\/]/.test(rawPath)) {
        if (await _attachDraggedImage('/api/local-file?path=' + encodeURIComponent(rawPath), { silent: true })) {
            return true;
        }
    }

    // 项目内优先走仓库文件接口，拿不到再退回本地文件预览接口
    if (projectState.currentProjectId) {
        const norm = (typeof _normalizeChatFilePath === 'function')
            ? _normalizeChatFilePath(rawPath)
            : rawPath.replace(/\\/g, '/');
        if (isImg && norm && !/^[a-zA-Z]:/.test(norm)) {
            const rawUrl = payload.repoKey
                ? `/api/projects/${encodeURIComponent(projectState.currentProjectId)}/repos/${encodeURIComponent(payload.repoKey)}/file-raw?path=${encodeURIComponent(norm)}`
                : `/api/projects/${encodeURIComponent(projectState.currentProjectId)}/git/file-raw?path=${encodeURIComponent(norm)}`;
            if (await _attachDraggedImage(rawUrl, { silent: true })) return true;
        }
        if (!isImg && norm && !/^[a-zA-Z]:/.test(norm)) {
            try {
                const branchParam = (!payload.repoKey && payload.branch) ? `&branch=${encodeURIComponent(payload.branch)}` : '';
                const data = await api(payload.repoKey
                    ? `/projects/${projectState.currentProjectId}/repos/${encodeURIComponent(payload.repoKey)}/file?path=${encodeURIComponent(norm)}`
                    : `/projects/${projectState.currentProjectId}/git/file?path=${encodeURIComponent(norm)}${branchParam}`);
                if (data && typeof data.content === 'string') {
                    const realPath = data.path || norm;
                    _addPendingChatDoc(realPath, data.content, { path: realPath });
                    return true;
                }
            } catch {}
        }
    }

    try {
        const data = await api('/chat/local-preview', {
            method: 'POST',
            body: { path: rawPath, hints: _collectChatPathHints() },
        });
        if (data.kind === 'image' && data.path) {
            return await _attachDraggedImage('/api/local-file?path=' + encodeURIComponent(data.path));
        }
        if (data.kind === 'text') {
            _addPendingChatDoc(data.filename || rawPath, data.content || '', { path: data.path || rawPath });
            return true;
        }
    } catch {}

    if (isImg) {
        showToast(`找不到图片: ${rawPath}`, 'error');
        return false;
    }

    // 磁盘上暂时读不到时，也作为链接芯片挂进聊天框，支持回删键删除
    _addPendingChatDoc(rawPath, '', { path: rawPath });
    return true;
}

function handleChatDragOver(e) {
    e.preventDefault();
    e.stopPropagation();
    if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
    (e.currentTarget?.querySelector?.('.chat-input-wrap') || e.currentTarget)?.classList?.add('drag-over');
}

function handleChatDragLeave(e) {
    e.preventDefault();
    e.stopPropagation();
    const wrap = e.currentTarget?.querySelector?.('.chat-input-wrap') || e.currentTarget;
    if (wrap && (!e.relatedTarget || !wrap.contains(e.relatedTarget))) {
        wrap.classList.remove('drag-over');
    }
}

async function handleChatDrop(e) {
    e.preventDefault();
    e.stopPropagation();
    document.querySelectorAll('.chat-input-wrap.drag-over, #chatPanel.drag-over').forEach(el => el.classList.remove('drag-over'));
    const dt = e.dataTransfer;
    if (!dt) return;

    const rawAsset = dt.getData(_ADS_ASSET_MIME);
    if (rawAsset) {
        try {
            const payload = JSON.parse(rawAsset);
            if (payload.kind === 'image') { await _attachDraggedImage(payload.src); return; }
            if (payload.kind === 'kb') { await _attachDraggedKb(payload); return; }
            if (payload.kind === 'file') { await _attachDraggedFile(payload); return; }
        } catch {}
    }

    const files = dt.files;
    if (files && files.length > 0) {
        handleFileAttachment(files);
        return;
    }

    const html = dt.getData('text/html') || '';
    if (html) {
        const imgM = html.match(/<img[^>]+src=["']([^"']+)["']/i);
        if (imgM && imgM[1]) {
            await _attachDraggedImage(imgM[1]);
            return;
        }
        const doc = new DOMParser().parseFromString(html, 'text/html');
        const payload = _extractDragPayload(doc.body.firstElementChild || doc.body);
        if (payload) {
            if (payload.kind === 'image') { await _attachDraggedImage(payload.src); return; }
            if (payload.kind === 'kb') { await _attachDraggedKb(payload); return; }
            if (payload.kind === 'file') { await _attachDraggedFile(payload); return; }
        }
    }

    const uri = (dt.getData('text/uri-list') || '').split(/\r?\n/).find(l => l && !l.startsWith('#')) || '';
    if (uri && (/^data:image\//i.test(uri) || /\/api\/local-file\?path=|\/external-sessions\/.*\/images\/|\/generated-images\/|\/(?:git|repos)\/.*\/(?:file-)?raw\?path=|\.(?:png|jpg|jpeg|gif|webp|bmp)(?:$|\?)/i.test(uri))) {
        await _attachDraggedImage(uri);
        return;
    }

    const text = (dt.getData('text/plain') || '').trim();
    if (text && _isClickableFilePath(text)) {
        await _attachDraggedFile({ kind: 'file', path: _stripPathNoise(text) });
    }
}



async function handleFileAttachment(files) {
    for (const file of files) {
        const ext = file.name.split('.').pop().toLowerCase();
        const isImage = /^(png|jpg|jpeg|gif|webp|bmp)$/.test(ext);

        // 图片：直接本地读取 base64，无需上传（和粘贴图片逻辑相同）
        if (isImage) {
            const reader = new FileReader();
            reader.onload = (ev) => {
                chatState.chatPendingImages.push(ev.target.result);
                renderChatImagePreviews();
            };
            reader.readAsDataURL(file);
            continue;
        }

        // 纯文本文件（MD/TXT/代码等）：直接客户端读取，全局聊天和项目内聊天均支持
        const isPlainText = /^(md|txt|csv|json|yaml|yml|toml|ini|conf|log|ts|js|py|java|cs|cpp|h|go|rs|swift|kt|sh|sql|xml|rb|php)$/.test(ext);
        if (isPlainText) {
            const reader = new FileReader();
            reader.onload = (ev) => {
                const text = ev.target.result || '';
                chatState.chatPendingDocs.push({ filename: file.name, text, chars: text.length });
                renderChatDocPreviews();
            };
            reader.readAsText(file, 'utf-8');
            continue;
        }

        // PDF/DOCX 等二进制文档：需要上传到后端提取文本，且必须在项目内
        if (!projectState.currentProjectId) {
            showToast('PDF/DOCX 等文件需要先进入项目再上传，MD/TXT 文件可直接发送', 'warning');
            continue;
        }
        const formData = new FormData();
        formData.append('file', file);
        try {
            const resp = await requestRaw(`${API}/projects/${projectState.currentProjectId}/chat/upload-attachment`, {
                method: 'POST',
                body: formData,
            });
            if (!resp.ok) {
                const err = await resp.json().catch(() => ({ detail: resp.statusText }));
                showToast(`上传失败: ${err.detail || resp.statusText}`, 'error');
                continue;
            }
            const result = await resp.json();
            if (result.type === 'image') {
                chatState.chatPendingImages.push(result.data_url);
                renderChatImagePreviews();
            } else if (result.type === 'document') {
                chatState.chatPendingDocs.push({
                    filename: result.filename,
                    text: result.text,
                    chars: result.text.length,
                });
                renderChatDocPreviews();
            }
        } catch (err) {
            showToast(`上传出错: ${err.message}`, 'error');
        }
    }
}

function _docChipIconText(filename) {
    const ext = (String(filename || '').split('.').pop() || '').toLowerCase();
    if (ext === 'md' || ext === 'markdown') return 'M↓';
    if (ext === 'json') return '{}';
    if (ext === 'yaml' || ext === 'yml' || ext === 'toml' || ext === 'ini') return '≡';
    if (ext === 'py') return 'PY';
    if (ext === 'js' || ext === 'jsx') return 'JS';
    if (ext === 'ts' || ext === 'tsx') return 'TS';
    if (ext === 'cpp' || ext === 'c' || ext === 'h' || ext === 'hpp') return 'C++';
    if (ext === 'cs') return 'C#';
    if (ext === 'pdf') return 'PDF';
    if (ext === 'docx' || ext === 'doc') return 'DOC';
    return '📄';
}

function _onChatDocChipClick(index) {
    const doc = chatState.chatPendingDocs[index];
    if (!doc) return;
    if (doc.kbId && typeof openKnowledgeDocFromChat === 'function') {
        openKnowledgeDocFromChat(doc.kbId);
        return;
    }
    if (doc.path && typeof openRepoFileFromChat === 'function') {
        openRepoFileFromChat(doc.path);
        return;
    }
    document.getElementById('chatInput')?.focus();
}

function renderChatDocPreviews() {
    const controls = createRenderActions();
    const container = document.getElementById('chatDocPreviews');
    _updateChatAttachBadge();
    if (!container) return;
    if (chatState.chatPendingDocs.length === 0) {
        container.innerHTML = '';
        container.style.display = 'none';
        return;
    }
    container.style.display = 'contents';
    controls.mount(container, chatState.chatPendingDocs.map((doc, i) => {
        const iconText = _docChipIconText(doc.filename);
        const charsText = doc.chars > 0
            ? (doc.chars >= 1000 ? `${(doc.chars / 1000).toFixed(1)}k 字符` : `${doc.chars} 字符`)
            : '';
        const titleParts = [doc.path || doc.filename, charsText, '按 Backspace 或点击 × 移除'].filter(Boolean);
        return `<span class="chat-doc-chip" ${controls.click(() => _onChatDocChipClick(i))} title="${escapeHtml(titleParts.join(' · '))}">`
            + `<span class="chat-doc-chip-icon">${escapeHtml(iconText)}</span>`
            + `<span class="chat-doc-chip-name">${escapeHtml(doc.filename)}</span>`
            + `<button type="button" class="chat-doc-chip-remove" ${controls.click(event => { event.stopPropagation(); removeChatDoc(i); })} title="移除附件">×</button>`
            + `</span>`;
    }).join(''));
}

function removeChatDoc(index) {
    chatState.chatPendingDocs.splice(index, 1);
    renderChatDocPreviews();
    document.getElementById('chatInput')?.focus();
}

/**
 * 切换聊天面板显示/隐藏
 */
// ==================== 全屏 & 分屏 ====================


let _chatSplitPanes = [];   // [{id, sessionId, el}] 额外分屏面板
let _chatActivePaneId = null; // 当前聚焦的分屏格 id

async function toggleProjectSwitcher() {
    const controls = createRenderActions();
    if (!chatState.chatFullscreen) return;  // 仅全屏模式下有效

    const existing = document.getElementById('projectSwitcherDropdown');
    if (existing) { existing.remove(); return; }

    const titleArea = document.getElementById('chatPanelTitleArea');
    const rect = titleArea?.getBoundingClientRect();

    const dropdown = document.createElement('div');
    dropdown.id = 'projectSwitcherDropdown';
    dropdown.style.cssText = `top:${(rect?.bottom || 48) + 4}px;left:${rect?.left || 12}px;`;
    controls.mount(dropdown, `
        <div class="ps-header">
            切换项目
            <button class="btn-icon" ${controls.click(() => document.getElementById('projectSwitcherDropdown').remove())} style="font-size:13px;">✕</button>
        </div>
        <div class="ps-list" id="psSwitcherList"><div style="padding:12px;color:var(--text-muted);font-size:12px;">加载中...</div></div>
        <div class="ps-global${projectState.currentProjectId ? '' : ' active'}" ${controls.click(() => _switchToGlobalChat())}>💬 全局 AI 助手（无项目）${projectState.currentProjectId ? '' : '<span style="font-size:10px;color:var(--primary);margin-left:8px;">当前</span>'}</div>`);
    document.body.appendChild(dropdown);

    // 点外部关闭
    setTimeout(() => document.addEventListener('click', function h(e) {
        if (!dropdown.contains(e.target) && e.target !== titleArea) {
            dropdown.remove(); document.removeEventListener('click', h);
        }
    }), 100);

    // 加载项目列表
    try {
        const data = await api('/projects');
        const projects = (data.projects || []).filter(p => p.id !== '__global__');
        const listEl = document.getElementById('psSwitcherList');
        if (!listEl) return;
        if (!projects.length) {
            listEl.innerHTML = '<div style="padding:12px;color:var(--text-muted);font-size:12px;">暂无项目</div>';
            return;
        }
        const colors = ['#6366f1','#8b5cf6','#06b6d4','#10b981','#f59e0b','#ef4444'];
        controls.mount(listEl, projects.map((p, i) => {
            const active = p.id === projectState.currentProjectId ? ' active' : '';
            const color = colors[i % colors.length];
            const initial = (p.name || '?')[0].toUpperCase();
            return `<div class="ps-item${active}" ${controls.click(() => _switchProjectInFullscreen(p.id, p))}>
                <div class="ps-item-icon" style="background:${color}22;color:${color};">${initial}</div>
                <div style="flex:1;min-width:0;">
                    <div style="font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(p.name)}</div>
                    <div style="font-size:11px;color:var(--text-muted);">${escapeHtml(p.tech_stack || p.description || '').slice(0,40)}</div>
                </div>
                ${p.id === projectState.currentProjectId ? '<span style="font-size:10px;color:var(--primary);">当前</span>' : ''}
            </div>`;
        }).join(''));
    } catch (e) {
        const listEl = document.getElementById('psSwitcherList');
        if (listEl) listEl.innerHTML = `<div style="padding:12px;color:var(--danger);font-size:12px;">加载失败: ${escapeHtml(e.message)}</div>`;
    }
}

async function _switchProjectInFullscreen(projectId, project) {
    document.getElementById('projectSwitcherDropdown')?.remove();
    if (projectId === projectState.currentProjectId) return;
    // 全屏状态下切项目：加载项目详情但保持全屏
    try {
        projectState.currentProjectId = projectId;
        projectState.currentProject = project || window._projectList?.find(p => p.id === projectId) || null;
        _updateChatPanelForContext();
        _persistChatWorkspace();
        // 补齐 showProjectDetail 的上下文切换（原来只改 currentProject + 重载聊天）：
        // - SSE 还连着旧项目，新项目的实时事件收不到、旧项目事件继续串台
        // - 日志面板还挂着旧项目的历史
        // - 工单抽屉还挂着旧项目工单
        // 刻意不调 enterProject（它会把全屏退掉）、不调 showPage（全屏下面板盖住页面）
        closeDrawer({ clear: true, persistRight: false });
        disconnectSSE();
        connectSSE(projectId);
        clearLogPanel();
        loadLogPanelHistory();
        // 全屏布局稳定后若仍没有内容，按当前模式补载一次。
        setTimeout(() => {
            if (!chatState.chatFullscreen) return;   // 已退出全屏：openRight 的补载会接管
            const box = document.getElementById('chatMessages');
            if (!box) return;
            const hasAnything = box.querySelector(
                '.chat-msg, .chat-confirm-card, .chat-action-card, .chat-welcome, .chat-typing, .chat-job-hint'
            );
            if (!hasAnything && !chatState.chatSending && !chatState.streamAbortController) {
                _reloadChatForCurrentMode();
            }
        }, 800);
        const data = await api(`/projects/${projectId}`);
        if (projectState.currentProjectId !== projectId) return;
        projectState.currentProject = data.project || data;
        _applyChatPanelTitle();
        _updateFullscreenProjectLabel();
    } catch (e) {
        if (projectState.currentProjectId !== projectId) return;
        showToast(`切换项目失败: ${e.message}`, 'error');
    }
}

function _switchToGlobalChat() {
    document.getElementById('projectSwitcherDropdown')?.remove();
    const leavingProject = !!projectState.currentProjectId;
    projectState.currentProjectId = null;
    projectState.currentProject = null;
    _applyChatPanelTitle();
    _clearChatPanelSessionTitle();
    _updateFullscreenProjectLabel();
    if (!leavingProject) {
        // 已经是全局：只修标题。以前这里直接 return，会话小字里的磁盘路径会一直挂着。
        if (projectState.currentChatSessionId) _updateChatPanelSessionTitle(projectState.currentChatSessionId, true);
        _persistChatWorkspace();
        return;
    }
    try { disconnectSSE(); } catch {}
    try { startGlobalLogPolling(); } catch {}
    _updateChatPanelForContext({ force: true });
    _persistChatWorkspace();
    // 与 _switchProjectInFullscreen 同款兜底：恢复流程中切换时消息区会停在空白
    setTimeout(() => {
        if (!chatState.chatFullscreen) return;
        const box = document.getElementById('chatMessages');
        if (!box) return;
        const hasAnything = box.querySelector(
            '.chat-msg, .chat-confirm-card, .chat-action-card, .chat-welcome, .chat-typing, .chat-job-hint'
        );
        if (!hasAnything && !chatState.chatSending && !chatState.streamAbortController) {
            _reloadChatForCurrentMode();
        }
    }, 800);
}

function _updateFullscreenProjectLabel() {
    const el = document.getElementById('chatHeaderProjectLabel');
    if (!el) return;
    if (chatState.chatFullscreen && projectState.currentProject?.name) {
        el.textContent = projectState.currentProject.name;
        el.style.display = '';
    } else {
        el.style.display = 'none';
    }
}

function toggleChatFullscreen() {
    if (typeof ticketState.ticketFullscreen !== 'undefined' && ticketState.ticketFullscreen) {
        toggleTicketFullscreen();
    }
    chatState.chatFullscreen = !chatState.chatFullscreen;
    // 黑板卡在「左侧栏 / 消息流内联」间搬移（全屏进侧栏，退出回内联）
    _syncGroupBoardPlacement();
    const btn = document.getElementById('chatFullscreenBtn');
    const splitBtn = document.getElementById('chatSplitBtn');
    const chat = document.getElementById('chatPanel');

    if (chatState.chatFullscreen) {
        // 壳层下 chat 挂在 .project-layout 内；全屏 CSS 会 display:none 整个 layout，
        // 必须先把 chat 挪到 body，否则「点了全屏却什么都看不见」。
        if (chat && chat.parentElement !== document.body) {
            document.body.appendChild(chat);
        }
        chatState.chatPanelOpen = true;
        document.body.classList.add('chat-open');
        // 显示面板自身关闭钮（壳层里被藏掉了）
        const closeBtn = document.getElementById('chatPanelCloseBtn');
        if (closeBtn) closeBtn.style.display = '';

        document.body.classList.add('chat-fullscreen');
        if (btn) { btn.textContent = '⊡'; btn.title = '退出全屏'; }
        if (splitBtn) splitBtn.style.display = '';
        // 全屏时收起右侧工作台/抽屉，避免残留占位
        try {
            if (typeof adsShell !== 'undefined' && adsShell.isProjectShell()) {
                adsShell.closeRight({ persist: false });
            } else {
                closeDrawer();
            }
        } catch { closeDrawer(); }
        _updateFullscreenProjectLabel();
        _persistChatWorkspace();
        // 挪到 body / 改高度后必须重钉到底部，否则停在会话顶部
        scrollChatToBottom({ settle: true });
    } else {
        document.body.classList.remove('chat-fullscreen');
        document.body.classList.remove('chat-split');
        if (btn) { btn.textContent = '⛶'; btn.title = '全屏'; }
        if (splitBtn) splitBtn.style.display = 'none';
        _destroyAllSplitPanes();
        _updateFullscreenProjectLabel();
        try {
            document.querySelector('.top-bar')?.style.removeProperty('display');
            const mb = document.getElementById('metricsBar');
            if (mb) {
                mb.style.removeProperty('top');
                mb.style.removeProperty('z-index');
            }
        } catch {}

        // 同项目壳层内退出全屏：只挂回右侧工作台，绝不 showProjectDetail/loadChatHistory
        // （后者会清空会话并刷掉「新建技能系统」等消息与确认卡）
        if (typeof adsShell !== 'undefined' && adsShell.isProjectShell() && projectState.currentProjectId) {
            if (projectState.workbenchProjectId !== projectState.currentProjectId) {
                showProjectDetail(projectState.currentProjectId);
            }
            const _chatScroll = _snapshotChatScroll();
            try { adsShell.remountChatToWorkbench(); } catch {}
            try { adsShell.openRight({ tab: 'chat' }); } catch {}
            _restoreChatScroll(_chatScroll);
            _persistChatWorkspace();
            return;
        }

        // 无壳层 / 无项目：回退到列表或进入项目页
        if (!chatState.chatSending && !chatState.streamAbortController) {
            if (projectState.currentProjectId) {
                showProjectDetail(projectState.currentProjectId);
            } else {
                showProjectList();
                if (chat && chat.parentElement !== document.body) {
                    document.body.appendChild(chat);
                }
                if (!chatState.chatPanelOpen) toggleChatPanel();
            }
            // 仅消息区为空时补载，避免冲掉已有 DOM
            setTimeout(() => {
                if (!_chatMessagesHasContent()) _reloadChatForCurrentMode();
            }, 100);
        } else if (typeof adsShell !== 'undefined' && adsShell.isProjectShell()) {
            try { adsShell.remountChatToWorkbench(); } catch {}
        }
        _persistChatWorkspace();
    }
    // 全屏时顶栏是被隐藏的，退出全屏顶栏回来，开关状态得跟上
    _syncTopbarChatToggle();
}

function _initChatSplitContainer() {
    const container = document.getElementById('chatSplitContainer');
    if (!container) return;
    container.innerHTML = '';
    _chatSplitPanes = [];
    _chatActivePaneId = null;
    document.body.classList.add('chat-split');

    const mainPane = _createSplitPane('main', projectState.currentChatSessionId, true);
    container.appendChild(mainPane.el);  // 先进 DOM
    _chatSplitPanes.push(mainPane);
    _focusSplitPane('main');

    // 主格内容：直接从 #chatMessages 逐个克隆子节点（思考面板+消息气泡都保留）
    const srcMessages = document.getElementById('chatMessages');
    const dstMessages = document.getElementById(mainPane.msgId);
    if (srcMessages && dstMessages) {
        dstMessages.innerHTML = '';
        Array.from(srcMessages.childNodes).forEach(node => {
            dstMessages.appendChild(node.cloneNode(true));
        });
        // 克隆后展开所有思考相关面板（分组轮次面板、推理链面板、旧思考面板）
        dstMessages.querySelectorAll('.chat-thinking-panel').forEach(p => {
            p.classList.add('ctp-expanded');
        });
        dstMessages.querySelectorAll('.crp-rounds-panel').forEach(p => {
            setTracePanelOpen(p, true);
        });
        dstMessages.querySelectorAll('.chat-reasoning-panel').forEach(p => {
            p.classList.remove('crp-collapsed');
        });
        requestAnimationFrame(() => { dstMessages.scrollTop = dstMessages.scrollHeight; });
    }

    requestAnimationFrame(_setSplitContainerHeight);
}

function _setSplitContainerHeight() {
    const panel = document.getElementById('chatPanel');
    const header = panel?.querySelector('.chat-panel-header');
    const container = document.getElementById('chatSplitContainer');
    if (!panel || !header || !container) return;
    const h = panel.clientHeight - header.offsetHeight;
    container.style.height = h + 'px';
    container.style.flex = 'none';
}

function _createSplitPane(id, sessionId, isMain = false) {
    const controls = createRenderActions();
    const paneId = `split-pane-${id}`;
    const msgId  = `split-msg-${id}`;
    const inputId = `split-input-${id}`;

    const el = document.createElement('div');
    el.className = 'chat-split-pane';
    el.id = paneId;

    const sessionLabel = isMain ? '主会话' : `分屏 ${_chatSplitPanes.length + 1}`;
    controls.mount(el, `
        <div class="chat-split-pane-header" ${controls.click(() => _focusSplitPane(id))}>
            <span style="font-weight:500;color:var(--text);">💬 ${sessionLabel}</span>
            <div style="display:flex;align-items:center;gap:4px;">
                <button class="btn-icon chat-panel-btn" ${controls.click(event => { event.stopPropagation(); _splitPaneHistory(id); })} title="历史对话" style="font-size:12px;padding:2px 5px;">🕐</button>
                ${!isMain ? `<span class="chat-split-pane-close" ${controls.click(event => { event.stopPropagation(); _closeSplitPane(id); })} title="关闭">✕</span>` : ''}
            </div>
        </div>
        <div class="chat-messages" id="${msgId}"></div>
        <div class="chat-panel-input" id="${inputId}">
            <div class="chat-input-wrap">
                <textarea class="chat-input" placeholder="输入消息…" rows="1"
                    ${controls.bind({focusin: () => _focusSplitPane(id),
                        keydown: event => _splitPaneKeydown(event, id),
                        input: (_event, node) => { node.style.height = 'auto'; node.style.height = Math.min(node.scrollHeight, 120) + 'px'; }})}></textarea>
                <button class="chat-send-btn" ${controls.click(() => _splitPaneSend(id))}>
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                        <line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/>
                    </svg>
                </button>
            </div>
        </div>`);

    // 注意：历史加载在 el 进入 DOM 之后才调用（由调用方负责）
    // 非主格（isMain=false）不继承主会话，sid 保持 null，各自独立
    const sid = isMain ? (sessionId || projectState.currentChatSessionId) : sessionId;
    return { id, sessionId: sid, el, msgId, inputId, isMain };
}

async function _loadSplitPaneHistory(msgId, sessionId) {
    const container = document.getElementById(msgId);
    if (!container) return;
    container.innerHTML = '<div style="padding:12px;color:var(--text-muted);font-size:12px;">加载中...</div>';
    try {
        const base = projectState.currentProjectId ? `/projects/${projectState.currentProjectId}` : '';
        const data = await api(`${base}/chat/sessions/${sessionId}/messages`);
        const messages = data.messages || [];
        container.innerHTML = '';
        if (!messages.length) {
            container.innerHTML = '<div style="padding:24px;text-align:center;color:var(--text-muted);font-size:13px;">暂无消息</div>';
            return;
        }
        messages.forEach(msg => appendChatBubble(
            msg.role, msg.content, msg.created_at,
            null, msg.images || [], [], msg.thinking || [],
            container, _msgLlmMeta(msg)
        ));
        container.scrollTop = container.scrollHeight;
    } catch (e) {
        container.innerHTML = `<div style="padding:12px;color:var(--danger);font-size:12px;">加载失败: ${escapeHtml(e.message)}</div>`;
    }
}

async function _splitPaneSend(paneId) {
    const controls = createRenderActions();
    const pane = _chatSplitPanes.find(p => p.id === paneId);
    if (!pane) return;
    const input = pane.el.querySelector('textarea');
    const text = input?.value.trim();
    if (!text) return;
    input.value = '';
    input.style.height = 'auto';

    const container = document.getElementById(pane.msgId);
    const projectId = projectState.currentProjectId;
    const ticketId = chatState.chatCurrentTicketId || ticketState.currentTimelineTicketId || undefined;
    const base = _sessionApiBase();

    // 追加用户消息
    appendChatBubble('user', text, new Date().toISOString(), null, [], [], [], container);
    container.scrollTop = container.scrollHeight;

    // 若还没有 session，先创建
    if (!pane.sessionId) {
        try {
            const s = await api(`${base}/sessions`, { method: 'POST', body: {} });
            pane.sessionId = s.id;
        } catch (_) {}
    }

    // 每个分屏格使用独立的思考上下文（通用模块复用）
    if (!pane.thinking) {
        pane.thinking = createThinkingContext(container);
    }
    pane.thinking.begin();

    // 使用流式端点（与主面板一致，可显示思考步骤）
    // 创建 chatTyping 元素（锚点）供思考面板插入
    const typingEl = document.createElement('div');
    typingEl.className = 'chat-msg assistant';
    typingEl.id = `chatTyping_${paneId}`;
    controls.mount(typingEl, `${_buildAssistantAvatar(controls)}
        <div class="chat-msg-content"><div class="chat-msg-bubble" style="display:inline-block;">
        <div class="chat-typing"><div class="chat-typing-dot"></div><div class="chat-typing-dot"></div><div class="chat-typing-dot"></div></div>
        </div></div>`);
    container.appendChild(typingEl);
    container.scrollTop = container.scrollHeight;

    try {
        await _sendChatStreamingToContainer(
            `${base}/stream`,
            { message: text, history: [], chat_session_id: pane.sessionId,
              project_id: projectId || undefined, ticket_id: ticketId },
            container,
            pane.thinking,
            typingEl,
        );
        // 滚动到底部
        container.scrollTop = container.scrollHeight;
    } catch (e) {
        typingEl.remove();
        const errEl = document.createElement('div');
        errEl.style.cssText = 'padding:8px 12px;font-size:12px;color:var(--danger);';
        errEl.textContent = `发送失败: ${e.message}`;
        container.appendChild(errEl);
    }
}

/**
 * 通用流式发送：支持自定义容器 + 思考上下文
 * 是 _sendChatStreaming 的容器化版本，用于分屏格。
 */
async function _sendChatStreamingToContainer(url, body, msgContainer, thinkingCtx, typingEl) {
    const startedAt = performance.now();
    const controls = createRenderActions();
    const bubbleWrapper = document.createElement('div');
    bubbleWrapper.className = 'chat-msg assistant _streaming';
    bubbleWrapper.style.display = 'none';
    controls.mount(bubbleWrapper, `
        ${_buildAssistantAvatar(controls)}
        <div class="chat-msg-content">
            <div class="chat-msg-bubble"></div>
            <div class="chat-msg-time">${formatTime(new Date().toISOString())}</div>
        </div>`);
    msgContainer.appendChild(bubbleWrapper);

    const bubble = bubbleWrapper.querySelector('.chat-msg-bubble');
    let fullText = '';
    const generatedImages = [];
    let finalAction = null;
    let thinkingSteps = [];
    let _lastRenderLen = 0;
    // J-3: Extended Thinking 推理链面板
    let reasoningPanel = null;
    let reasoningBuf = '';
    let reasoningBodyEl = null;

    const response = await requestRaw(`${API}${url}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);

    // 复用与 _sendChatStreaming 相同的 SSE 解析逻辑（event: 行 + data: 行）
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buf = '';
    let curEvent = '';

    while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        if (!msgContainer.isConnected) continue;
        buf += decoder.decode(value, { stream: true });
        const lines = buf.split('\n');
        buf = lines.pop();

        for (const line of lines) {
            if (line.startsWith('event: ')) {
                curEvent = line.slice(7).trim();
                continue;
            }
            if (!line.startsWith('data: ')) continue;
            let data;
            try { data = JSON.parse(line.slice(6)); } catch { curEvent = ''; continue; }

            if (curEvent === 'turn_begin') {
                _cliSessionAdoptTurnId(data.turn_id);
            } else if (curEvent === 'text_delta') {
                if (bubbleWrapper.style.display === 'none') {
                    typingEl?.remove();
                    bubbleWrapper.style.display = '';
                }
                fullText += data.delta;
                if (fullText.length - _lastRenderLen >= 100) {
                    controls.mount(bubble, formatChatContent(controls, fullText));
                    _lastRenderLen = fullText.length;
                    msgContainer.scrollTop = msgContainer.scrollHeight;
                }
            } else if (curEvent === 'tool_start') {
                const hint = _extractArgsHint(data.tool, data.input);
                thinkingCtx?.append({ step: 'start', tool: data.tool, args_hint: hint, task_id: data.task_id || '' });
            } else if (curEvent === 'thinking_delta') {
                // J-3: 推理链流式文本 — 追加到推理面板
                reasoningBuf += data.delta || '';
                if (!reasoningPanel) {
                    reasoningPanel = document.createElement('div');
                    reasoningPanel.className = 'chat-reasoning-panel';
                    controls.mount(reasoningPanel, `
                        <div class="crp-header" ${controls.click((_event, node) => node.closest('.chat-reasoning-panel').classList.toggle('crp-collapsed'))}>
                            <span class="crp-icon">💭</span>
                            <span class="crp-title">思考过程</span>
                            <span class="crp-toggle">∨</span>
                        </div>
                        <div class="crp-body"></div>`);
                    const insertBefore = typingEl || bubbleWrapper;
                    insertBefore.parentNode?.insertBefore(reasoningPanel, insertBefore);
                    reasoningBodyEl = reasoningPanel.querySelector('.crp-body');
                }
                if (reasoningBodyEl) reasoningBodyEl.textContent = reasoningBuf;
            } else if (curEvent === 'thinking_done') {
                // J-3: 推理链完成 — 折叠面板，更新标题
                if (reasoningPanel) {
                    const title = reasoningPanel.querySelector('.crp-title');
                    if (title) title.textContent = `思考过程 · ${reasoningBuf.length} 字`;
                    reasoningPanel.classList.add('crp-collapsed');
                }
                reasoningBuf = '';
            } else if (curEvent === 'tool_done') {
                generatedImages.push(...generatedToolImages(data));
                const durationMs = data.duration_ms || 0;
                const argsHint   = data.args_hint   || '';
                thinkingSteps.push({ tool: data.tool, args_hint: argsHint,
                                     summary: data.summary || '', duration_ms: durationMs });
                thinkingCtx?.append({ step: 'done', tool: data.tool,
                                      summary: data.summary || '', duration_ms: durationMs });
            } else if (curEvent === 'action') {
                finalAction = { ...data };
            } else if (curEvent === 'error' || curEvent === 'budget_exceeded') {
                const errMsg = data.message || data.reason || '未知错误';
                bubble.innerHTML = `<span style="color:var(--warning);">⚠️ ${escapeHtml(errMsg)}</span>`;
                bubbleWrapper.style.display = '';
                bubbleWrapper.classList.remove('_streaming');
                thinkingCtx?.finish();
                typingEl?.remove();
                curEvent = '';
                return { reply: errMsg, action: null };
            } else if (curEvent === 'message_done') {
                thinkingSteps = data.thinking_steps || thinkingSteps;
                curEvent = '';
                break;
            }
            curEvent = '';
        }
    }

    if (!msgContainer.isConnected) return;
    // 最终渲染
    if (fullText || generatedImages.length) {
        controls.mount(bubble, formatAssistantChatContent(controls, fullText, generatedImages));
        bubbleWrapper.style.display = '';
    }
    bubbleWrapper.classList.remove('_streaming');
    thinkingCtx?.finish();
    typingEl?.remove();

    // 添加工具栏
    if (fullText && fullText.trim()) {
        bubbleWrapper.dataset.turnElapsedMs = performance.now() - startedAt;
        const content = bubbleWrapper.querySelector('.chat-msg-content');
        if (content) controls.append(content, _buildChatBubbleToolbarHtml(controls, projectState.currentProjectId));
    }

    return { reply: fullText, action: finalAction };
}

function _splitPaneKeydown(e, paneId) {
    if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        _splitPaneSend(paneId);
    }
}

async function addChatSplitPane() {
    if (!chatState.chatFullscreen) return;
    if (_chatSplitPanes.length >= 3) {
        showToast('最多支持 3 个分屏', 'warning');
        return;
    }
    const container = document.getElementById('chatSplitContainer');
    if (!container) return;

    // 第一次点分屏：先初始化主面板（加载当前会话历史到左格）
    if (_chatSplitPanes.length === 0) {
        _initChatSplitContainer();  // 创建主格 + 激活 body.chat-split
    }

    // 空格不创建会话；第一次发送时再绑定，切项目或关闭面板无需删除历史。
    const id = `extra-${Date.now()}`;
    const pane = _createSplitPane(id, null, false);
    container.appendChild(pane.el);
    _chatSplitPanes.push(pane);
    _focusSplitPane(id);

    const msgEl = document.getElementById(pane.msgId);
    if (msgEl) msgEl.innerHTML = '<div style="padding:24px;text-align:center;color:var(--text-muted);font-size:13px;">💬 新对话<br><small>输入消息开始聊天</small></div>';

    requestAnimationFrame(_setSplitContainerHeight);

    if (_chatSplitPanes.length >= 3) {
        const btn = document.getElementById('chatSplitBtn');
        if (btn) btn.style.display = 'none';
    }
}

function _focusSplitPane(id) {
    _chatActivePaneId = id;
    // 更新所有格的 active 样式
    document.querySelectorAll('.chat-split-pane').forEach(el => {
        el.style.borderTop = el.id === `split-pane-${id}`
            ? '2px solid var(--primary)'
            : '2px solid transparent';
    });
}

async function _splitPaneHistory(paneId) {
    const controls = createRenderActions();
    const pane = _chatSplitPanes.find(p => p.id === paneId);
    if (!pane) return;

    const existingPicker = document.getElementById('splitHistoryPicker');
    if (existingPicker) { existingPicker.remove(); return; }

    const paneEl = document.getElementById(`split-pane-${paneId}`);
    const rect = paneEl?.getBoundingClientRect();

    // 创建与主面板相同风格的历史面板
    const picker = document.createElement('div');
    picker.id = 'splitHistoryPicker';
    picker.style.cssText = `position:fixed;z-index:9999;background:var(--bg-card);
        border:1px solid var(--border);border-radius:10px;
        box-shadow:0 6px 24px rgba(0,0,0,.35);
        width:320px;max-height:480px;display:flex;flex-direction:column;
        top:${(rect?.top || 60) + 36}px;left:${rect?.left || 10}px;`;
    controls.mount(picker, `
        <div style="display:flex;align-items:center;justify-content:space-between;
            padding:10px 14px;border-bottom:1px solid var(--border);flex-shrink:0;">
            <span style="font-weight:600;font-size:13px;">历史对话</span>
            <button class="btn-icon" ${controls.click(() => document.getElementById('splitHistoryPicker').remove())} style="font-size:14px;">✕</button>
        </div>
        <div id="splitHistoryPickerList" style="overflow-y:auto;flex:1;padding:4px 0;">
            <div style="padding:12px;color:var(--text-muted);font-size:12px;">加载中...</div>
        </div>`);
    document.body.appendChild(picker);

    // 点外部关闭
    setTimeout(() => document.addEventListener('click', function h(e) {
        if (!picker.contains(e.target)) { picker.remove(); document.removeEventListener('click', h); }
    }), 100);

    // 加载会话列表，复用主面板的分组 + 样式
    try {
        const data = await api(`${_sessionApiBase()}/sessions`);
        if (!picker.isConnected) return;
        // 过滤掉空会话（0条消息）和群聊会话（source=group，属于群聊 Tab）
        const sessions = (data.sessions || []).filter(s => (s.message_count || 0) > 0 && s.source !== 'group');
        // 顺带刷新标题缓存（聊天面板头部小字用；含 0 条消息的会话也缓存）
        for (const s of (data.sessions || [])) _chatSessionTitles[s.id] = s;
        const listEl = picker.querySelector('#splitHistoryPickerList');
        if (!listEl) return;

        if (!sessions.length) {
            listEl.innerHTML = '<div style="padding:12px;color:var(--text-muted);font-size:12px;">暂无历史对话</div>';
            return;
        }

        // 按日期分组（与主面板一致）
        const groups = { '今天': [], '本周': [], '更早': [] };
        const now = new Date();
        const todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate());
        const weekStart = new Date(todayStart); weekStart.setDate(todayStart.getDate() - 7);
        for (const s of sessions) {
            const d = new Date(s.updated_at || s.created_at);
            if (d >= todayStart) groups['今天'].push(s);
            else if (d >= weekStart) groups['本周'].push(s);
            else groups['更早'].push(s);
        }

        let html = '';
        for (const [label, items] of Object.entries(groups)) {
            if (!items.length) continue;
            html += `<div class="chat-history-group">${label}</div>`;
            for (const s of items) {
                const isCurrent = s.id === pane.sessionId;
                const active = isCurrent ? ' active' : '';
                const dt = _sessionDisplayTitle(s);
                const currentBadge = isCurrent
                    ? `<span style="font-size:10px;padding:1px 5px;border-radius:3px;background:rgba(99,102,241,.15);color:var(--primary);margin-left:3px;">当前</span>`
                    : '';
                html += `<div class="chat-history-item${active}"
                    ${controls.click(() => { _loadSplitPaneSession(paneId,s.id); document.getElementById('splitHistoryPicker').remove(); })}>
                    <span class="hi-icon">💬</span>
                    <span class="hi-title" title="${escapeHtml(dt)}">${escHtml(dt)}</span>
                    ${currentBadge}
                    <span class="hi-meta" style="margin-left:auto;">${s.message_count || 0}条</span>
                </div>`;
            }
        }
        controls.mount(listEl, html);
    } catch (e) {
        const listEl = picker.querySelector('#splitHistoryPickerList');
        if (listEl) listEl.innerHTML = `<div style="padding:12px;color:var(--danger);font-size:12px;">加载失败: ${escapeHtml(e.message)}</div>`;
    }
}

async function _loadSplitPaneSession(paneId, sessionId) {
    const pane = _chatSplitPanes.find(p => p.id === paneId);
    if (!pane) return;
    pane.sessionId = sessionId;
    await _loadSplitPaneHistory(pane.msgId, sessionId);
}

function _closeSplitPane(id) {
    const idx = _chatSplitPanes.findIndex(p => p.id === id);
    if (idx === -1) return;
    const pane = _chatSplitPanes[idx];
    pane.el.remove();
    _chatSplitPanes.splice(idx, 1);

    // 只剩 ≤1 格时退出分屏模式，恢复主面板
    if (_chatSplitPanes.length <= 1) {
        _destroyAllSplitPanes();   // 清空容器 + 移除 body.chat-split
        loadChatHistory();         // 恢复主面板消息
        return;
    }

    // 还有多格，恢复分屏按钮
    const splitBtn = document.getElementById('chatSplitBtn');
    if (splitBtn) splitBtn.style.display = '';
}

function _destroyAllSplitPanes() {
    document.getElementById('splitHistoryPicker')?.remove();
    const container = document.getElementById('chatSplitContainer');
    if (container) container.innerHTML = '';
    _chatSplitPanes = [];
    document.body.classList.remove('chat-split');
    // 重新显示分屏按钮（下次进全屏可继续分屏）
    const splitBtn = document.getElementById('chatSplitBtn');
    if (splitBtn && chatState.chatFullscreen) splitBtn.style.display = '';
}

/**
 * 顶栏 AI 面板开关的状态同步（列表页那个）。
 *
 * chatPanelOpen 会被好几条路径改：toggleChatPanel、进出全屏、刷新后的
 * _restoreChatWorkspace、壳层里的 _syncChatOpenFlag。只在 toggleChatPanel 里
 * 更新按钮的话，刷新进来面板是开的、按钮却还写着「显示」。
 */
function _syncTopbarChatToggle() {
    const btn = document.getElementById('topbarChatToggle');
    if (!btn) return;
    const open = !!chatState.chatPanelOpen;
    btn.classList.toggle('active', open);
    btn.setAttribute('aria-expanded', open ? 'true' : 'false');
    const label = open ? '隐藏 AI 助手面板' : '显示 AI 助手面板';
    btn.title = label;
    btn.setAttribute('aria-label', label);
}

function toggleChatPanel() {
    // 项目壳层：AI 在右侧工作台，不再用 fixed + margin-right
    if (typeof adsShell !== 'undefined' && adsShell.isProjectShell()) {
        const st = adsShell.getState();
        const chatVisible = st.rightOpen && (st.rightMode === 'split' || st.rightTab === 'chat');
        if (chatVisible && st.rightMode !== 'split') {
            adsShell.closeRight();
        } else if (chatVisible && st.rightMode === 'split') {
            // 分屏时顶栏按钮：切到对话焦点；再次可关整栏——这里改为关整栏更符合「收起」
            adsShell.closeRight();
        } else {
            adsShell.openRight({ tab: 'chat' });
        }
        return;
    }

    chatState.chatPanelOpen = !chatState.chatPanelOpen;

    if (chatState.chatPanelOpen) {
        document.body.classList.add('chat-open');

        // 根据是否在项目内，决定显示/隐藏模式切换栏
        const modeBar = document.getElementById('chatModeBar');
        const modeBtn = document.getElementById('chatModeBtn');
        if (projectState.currentProjectId) {
            modeBar.style.display = '';
            modeBtn.style.display = '';
        } else {
            modeBar.style.display = 'none';
            modeBtn.style.display = 'none';
            // 无项目时强制全局模式
            if (chatState.chatMode !== 'global') setChatMode('global');
        }

        // 加载聊天历史（已有内容则保留，避免全屏/开关面板冲掉确认卡）
        if (!_chatMessagesHasContent()) {
            _reloadChatForCurrentMode();
        }
    } else {
        document.body.classList.remove('chat-open');
    }
    _syncTopbarChatToggle();
}

/**
 * 聊天面板宽度拖拽调整
 */


/**
 * 设置聊天模式
 */
function setChatMode(mode, { deferHistory = false } = {}) {
    chatState.chatMode = mode;
    syncChatSessionInfo();

    // 更新 Tab 样式
    document.getElementById('chatModeGlobal')?.classList.toggle('active', mode === 'global');
    document.getElementById('chatModeJob')?.classList.toggle('active', mode === 'job');
    document.getElementById('chatModeGroup')?.classList.toggle('active', mode === 'group');

    // 会话标题小字只属于 AI助手（global）Tab —— 工单/群聊不是会话，不跟着显示
    const sessTitleEl = document.getElementById('chatPanelSessionTitle');
    if (sessTitleEl) {
        if (mode === 'global') {
            _updateChatPanelSessionTitle(projectState.currentChatSessionId);
        } else {
            sessTitleEl.textContent = '';
            sessTitleEl.title = '';
            sessTitleEl.style.display = 'none';
        }
    }

    // 切换容器显隐
    const mainContainer = document.getElementById('chatMessages');
    const groupContainer = document.getElementById('groupChatMessages');
    if (mode === 'group') {
        mainContainer.style.display = 'none';
        groupContainer.style.display = '';
    } else {
        mainContainer.style.display = '';
        groupContainer.style.display = 'none';
    }
    // 「新建」按钮按模式切换行为：群聊=新建群聊，其余=新建对话
    const _newBtn = document.getElementById('newChatBtn');
    if (_newBtn) _newBtn.title = mode === 'group' ? '新建群聊（新话题/新黑板）' : '新建对话';
    // 「🆕 新话题」开关只在群聊显示
    const _fntBtn = document.getElementById('forceNewTopicBtn');
    if (_fntBtn) _fntBtn.style.display = mode === 'group' ? '' : 'none';

    // 更新标题
    const titleEl = document.getElementById('chatPanelTitle');
    const iconEl = document.getElementById('chatPanelIcon');
    const inputArea = document.getElementById('chatPanelInput');

    if (mode === 'global') {
        _applyChatPanelTitle();
        iconEl.textContent = '💬';
        inputArea.style.display = '';
        if (!deferHistory) loadChatHistory();
    } else if (mode === 'job') {
        titleEl.textContent = '工单对话';
        iconEl.textContent = '🔧';
        inputArea.style.display = 'none';
        loadAllTicketConversations();
    } else if (mode === 'group') {
        titleEl.textContent = 'Agent 群聊';
        iconEl.textContent = '👥';
        inputArea.style.display = '';
        // 只在首次切入时加载历史，保留后续追加的气泡
        if (groupContainer.children.length === 0) {
            loadGroupChat();
        }
    }

    // 切走群聊模式时收起黑板侧栏
    _applyGroupBoardPlacement();
    // 切走群聊模式时收起群成员面板（面板渲染在 group-chat.js，这里只动显隐 class）
    if (mode !== 'group') document.body.classList.remove('chat-members-right');
}

/**
 * 切换聊天模式（循环：global → job → group → global）
 */
function toggleChatMode() {
    const next = { global: 'job', job: 'group', group: 'global' };
    setChatMode(next[chatState.chatMode] || 'global');
}

// localStorage 持久化 key（全局聊天，无项目）
const _GLOBAL_CHAT_STORAGE_KEY = 'ai_dev_global_chat_v1';

// 只保存消息数据。额外的命令输出和确认卡保留阅读文本，刷新后不能重放操作。
function _globalChatNotices(container) {
    const notices = [];
    let after = 0;
    for (const row of container.children) {
        if (row.id === 'chatTyping') continue;
        if (row.matches('.chat-msg.user, .chat-msg.assistant')) after++;
        const parts = row.matches('.system-msg, .chat-action-card')
            ? [row] : [...row.querySelectorAll('.chat-action-card')];
        for (const part of parts) {
            const text = (part.innerText || part.textContent || '').trim();
            if (text) notices.push({after, text});
        }
    }
    return notices;
}

function _saveGlobalChatToStorage() {
    if (projectState.currentProjectId) return;
    const container = document.getElementById('chatMessages');
    if (!container) return;
    try {
        localStorage.setItem(_GLOBAL_CHAT_STORAGE_KEY, JSON.stringify({
            version: 2, sessionId: projectState.currentChatSessionId, history: chatState.chatHistory,
            notices: _globalChatNotices(container), savedAt: Date.now(),
        }));
    } catch (_) { /* 存储空间已满时保留上次快照 */ }
}

function _storedChatParts(content) {
    if (!Array.isArray(content)) return {text: typeof content === 'string' ? content : '', images: []};
    const texts = [], images = [];
    for (const part of content) {
        if (part?.type === 'text' && typeof part.text === 'string') texts.push(part.text);
        const src = part?.source;
        if (part?.type === 'image' && src?.type === 'base64' &&
            /^image\/(png|jpeg|webp|gif|bmp)$/i.test(src.media_type) &&
            typeof src.data === 'string' && /^[A-Za-z0-9+/=\s]+$/.test(src.data)) {
            images.push('data:' + src.media_type + ';base64,' + src.data);
        }
    }
    return {text: texts.join('\n'), images};
}

function _loadGlobalChatFromStorage(sessionId = null) {
    const container = document.getElementById('chatMessages');
    if (!container || projectState.currentProjectId) return false;
    try {
        const data = JSON.parse(localStorage.getItem(_GLOBAL_CHAT_STORAGE_KEY));
        if (!Array.isArray(data?.history) || (sessionId && data.sessionId !== sessionId)) return false;
        const history = data.history.filter(m => m && ['assistant', 'user'].includes(m.role) &&
            (typeof m.content === 'string' || Array.isArray(m.content)));
        const notes = Array.isArray(data.notices) ? data.notices : [];
        if (!history.length && !notes.length) return false;
        const byPosition = new Map();
        for (const note of notes) {
            if (!Number.isInteger(note?.after) || typeof note.text !== 'string') continue;
            const pos = Math.max(0, Math.min(history.length, note.after));
            if (!byPosition.has(pos)) byPosition.set(pos, []);
            byPosition.get(pos).push(note.text);
        }
        container.replaceChildren();
        chatState.chatHistory = history;
        for (let pos = 0; pos <= history.length; pos++) {
            for (const text of byPosition.get(pos) || []) {
                const row = uiNode('div', 'chat-msg system-msg');
                row.appendChild(uiNode('div', 'cmd-result', text));
                container.appendChild(row);
            }
            if (pos < history.length) {
                const {text, images} = _storedChatParts(history[pos].content);
                appendChatBubble(history[pos].role, text, null, null, images, [], [], container);
            }
        }
        _markChatRendered();
        scrollChatToBottom();
        return true;
    } catch (_) { return false; }
}

export function initChatPanel() {
    document.addEventListener('paste', (e) => {
        // 只在焦点在聊天输入框时处理
        const active = document.activeElement;
        const chatInput = document.getElementById('chatInput');
        if (!chatInput || active !== chatInput) return;
        handleChatImagePaste(e);
    });
    document.addEventListener('dragstart', (e) => {
        const dt = e.dataTransfer;
        if (!dt) return;
        const payload = _extractDragPayload(e.target);
        if (!payload) return;
        dt.effectAllowed = 'copy';
        try { dt.setData(_ADS_ASSET_MIME, JSON.stringify(payload)); } catch {}
        if (payload.kind === 'file' && payload.path) {
            try { dt.setData('text/plain', payload.path); } catch {}
        } else if (payload.kind === 'kb') {
            try { dt.setData('text/plain', payload.title || payload.ref || `ads-kb:${payload.id}`); } catch {}
        } else if (payload.kind === 'image' && payload.src) {
            try { dt.setData('text/uri-list', payload.src); } catch {}
            try { dt.setData('text/plain', payload.src); } catch {}
        }
    });
    document.addEventListener('DOMContentLoaded', () => {
        const panel = document.getElementById('chatPanel');
        if (!panel || panel.dataset.assetDropBound === '1') return;
        panel.dataset.assetDropBound = '1';
        panel.addEventListener('dragover', (e) => {
            if (e.target.closest('#chatFilePane')) return;
            handleChatDragOver(e);
        });
        panel.addEventListener('dragleave', (e) => {
            if (e.target.closest('#chatFilePane')) return;
            handleChatDragLeave(e);
        });
        panel.addEventListener('drop', (e) => {
            if (e.target.closest('#chatFilePane')) return;
            handleChatDrop(e);
        });
    });
    // 拖动期间不往 :root 写自定义属性（可继承，整篇文档逐帧重算样式），直接写不可继承的内联宽度；
    // 松手后清掉内联，还原成 --chat-panel-preferred-width，clamp 和窄屏规则照常生效。
    const chatPanel = document.getElementById('chatPanel');
    const listPage = document.getElementById('projectListPage');
    let reserves = false, drawers = [], frozen = [], width = 0;
    bindSidePanelResizer(document.getElementById('chatPanelResize'), chatPanel, 300,
        value => {
            width = value;
            if (!chatPanel.style.width) {
                // 窄屏下 CSS 给列表页的 margin-right 是 0，此时不能再内联挤它
                reserves = !!listPage && getComputedStyle(listPage).marginRight !== '0px';
                drawers = [...document.querySelectorAll('.drawer.docked.active')];
                // 列表页面板内容按拖动前的宽度冻结，大量项目卡片不逐帧重排，见 shell.css
                frozen = [...document.querySelectorAll('#projectListPage .global-panel > *')];
                frozen.forEach(el => el.style.setProperty('--ads-list-freeze-width', el.getBoundingClientRect().width + 'px'));
            }
            chatPanel.style.width = width + 'px';
            if (reserves) {
                listPage.style.marginRight = width + 'px';
                drawers.forEach(drawer => { drawer.style.right = width + 'px'; });
            }
        },
        () => {
            chatPanel.style.width = '';
            if (reserves) {
                listPage.style.marginRight = '';
                drawers.forEach(drawer => { drawer.style.right = ''; });
                drawers = [];
            }
            frozen.forEach(el => el.style.removeProperty('--ads-list-freeze-width'));
            frozen = [];
            document.documentElement.style.setProperty('--chat-panel-preferred-width', width + 'px');
        });
}

export {
    _destroyAllSplitPanes,
    _docChipIconText,
    _loadGlobalChatFromStorage,
    _nextCardId,
    _saveGlobalChatToStorage,
    _syncTopbarChatToggle,
    _updateFullscreenProjectLabel,
    addChatSplitPane,
    handleChatDragLeave,
    handleChatDragOver,
    handleChatDrop,
    handleFileInputChange,
    openFileAttachment,
    removeChatDoc,
    renderChatDocPreviews,
    renderChatImagePreviews,
    setChatMode,
    toggleChatFullscreen,
    toggleChatMode,
    toggleChatPanel,
    toggleProjectSwitcher,
};
