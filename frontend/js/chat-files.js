import { API, _persistChatWorkspace } from '../app.js';
import { showToast } from './agents.js';
import { api, requestRaw } from './api.js';
import {
    _destroyAllSplitPanes, _docChipIconText, _updateFullscreenProjectLabel,
    renderChatDocPreviews, renderChatImagePreviews, toggleChatFullscreen, toggleChatPanel,
} from './chat-panel.js';
import { loadTicketConversations, newChatSession, refreshSessionMaterials } from './chat-sessions.js';
import { _openLocalImageFile } from './chat-thinking.js';
import { _restoreChatScroll, _snapshotChatScroll, autoResizeChatInput, scrollChatToBottom } from './commands.js';
import { createRenderActions } from './dom/list-controls.js';
import { escHtml, escapeHtml } from './dom/text.js';
import { _markChatRendered, _withChatReloadSuppressed, showProjectDetail, switchTab } from './navigation.js';
import { _previewKnowledgeIndexModal } from './settings.js';
import { builtinPreviewHref } from './preview-url.js';
import { adsShell } from './shell.js';
import { chatState, externalSessionsState, projectState, repoState, ticketState } from './state.js';
import { pickIcebreakOption, toggleTicketFullscreen } from './ticket-artifacts.js';
import {
    _highlightMdCode, _renderMdDocument, _resolveChatFileTarget, _saveRepoPref, formatTime,
    getFileIcon, openPathInExplorer, viewRepoFile,
} from './workspace-files.js';

/** 复制气泡内容到剪贴板 */
function copyChatBubble(btn) {
    const bubble = btn.closest('.chat-msg-content').querySelector('.chat-msg-bubble');
    const text = bubble ? (bubble.innerText || bubble.textContent) : '';
    navigator.clipboard.writeText(text.trim()).then(() => {
        const orig = btn.innerHTML;
        btn.innerHTML = '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg> 已复制';
        btn.style.color = 'var(--success)';
        setTimeout(() => { btn.innerHTML = orig; btn.style.color = ''; }, 2000);
    }).catch(() => showToast('复制失败', 'error'));
}

function _hideChatBubbleContextMenu() {
    document.getElementById('chatBubbleCtxMenu')?.remove();
}

function _selectChatBubbleContents(bubble) {
    if (!bubble) return;
    const range = document.createRange();
    range.selectNodeContents(bubble);
    const sel = window.getSelection();
    if (!sel) return;
    sel.removeAllRanges();
    sel.addRange(range);
}

/**
 * 通用气泡菜单。items: {label, run, disabled?, sep?, toast?}
 * sep 渲染分隔线；toast 是 run 成功后的提示文案（不传则不提示）。
 */
function _showChatBubbleContextMenu(x, y, items) {
    _hideChatBubbleContextMenu();
    const menu = document.createElement('div');
    menu.id = 'chatBubbleCtxMenu';
    menu.className = 'chat-bubble-ctx-menu';
    menu.innerHTML = items.map((it, i) => it.sep
        ? '<div class="chat-bubble-ctx-sep"></div>'
        : `<button type="button" class="chat-bubble-ctx-item" data-idx="${i}"${it.disabled ? ' disabled' : ''}>${escHtml(it.label)}</button>`
    ).join('');
    document.body.appendChild(menu);
    const pad = 6;
    const mw = menu.offsetWidth;
    const mh = menu.offsetHeight;
    const left = Math.min(x, window.innerWidth - mw - pad);
    const top = Math.min(y, window.innerHeight - mh - pad);
    menu.style.left = `${Math.max(pad, left)}px`;
    menu.style.top = `${Math.max(pad, top)}px`;
    menu.querySelectorAll('.chat-bubble-ctx-item').forEach(btn => {
        btn.addEventListener('click', async (ev) => {
            ev.stopPropagation();
            const item = items[+btn.dataset.idx];
            if (!item || item.disabled) return;
            try {
                await item.run();
                if (item.toast) showToast(item.toast, 'success');
            } catch {
                showToast(item.toast ? '复制失败' : '操作失败', 'error');
            }
            _hideChatBubbleContextMenu();
        });
    });
}

/** 聊天里的文件引用右键菜单：打开 / 在资源管理器中显示 / 复制路径 */
function _showChatFileContextMenu(x, y, link) {
    if (!String(link.dataset.filePath || '').trim()) return false;
    // 只有文件名的引用：用菜单项时等路径查完再执行，提示里也能看到完整路径
    const settle = async () => {
        await _resolveBareChatFileLink(link);
        return String(link.dataset.filePath || '').trim();
    };
    const missing = (path) => { showToast(`当前项目里没找到 ${path}`, 'warning'); };
    // 绝对路径原样用；仓库相对路径拼项目根
    const absFor = (path) => (/^[A-Za-z]:\//.test(path) ? path : _absPathForOpenTab(null, _normalizeChatFilePath(path)));
    _showChatBubbleContextMenu(x, y, [
        {
            label: '打开文件',
            run: async () => {
                const path = await settle();
                if (link.dataset.missing === '1') return missing(path);
                openRepoFileFromChat(path);
            },
        },
        {
            label: '在文件资源管理器中显示',
            disabled: !projectState.currentProjectId,
            run: async () => {
                const path = await settle();
                if (link.dataset.missing === '1') return missing(path);
                openPathInExplorer(absFor(path));
            },
        },
        { sep: true },
        { label: '复制路径', run: async () => navigator.clipboard.writeText(await settle()), toast: '已复制' },
    ]);
    return true;
}

/** 聊天气泡：选中文字后右键复制（桌面 WebView 常无系统菜单） */
function initChatBubbleContextMenu() {
    if (document.body.dataset.chatBubbleCtxBound === '1') return;
    document.body.dataset.chatBubbleCtxBound = '1';

    const bubbleFromEvent = (target) => {
        const bubble = target?.closest?.('.chat-msg-bubble');
        if (!bubble) return null;
        if (bubble.closest('#chatMessages, #groupChatMessages, .chat-messages, .chat-split-pane')) return bubble;
        return null;
    };

    document.addEventListener('contextmenu', (e) => {
        // 文件引用芯片：文件菜单（在气泡文字菜单之前拦截）
        const fileLink = e.target?.closest?.('.chat-msg-bubble .chat-file-link, .chat-msg-bubble .err-file-link');
        if (fileLink) {
            e.preventDefault();
            e.stopPropagation();
            _showChatFileContextMenu(e.clientX, e.clientY, fileLink);
            return;
        }
        const bubble = bubbleFromEvent(e.target);
        if (!bubble) return;
        e.preventDefault();
        e.stopPropagation();
        const sel = window.getSelection();
        let selectedText = '';
        if (sel && sel.rangeCount && !sel.isCollapsed) {
            const anchor = sel.anchorNode;
            const focus = sel.focusNode;
            if (bubble.contains(anchor) && bubble.contains(focus)) {
                selectedText = sel.toString();
            }
        }
        _showChatBubbleContextMenu(e.clientX, e.clientY, [
            {
                label: '复制',
                disabled: !selectedText,
                run: () => navigator.clipboard.writeText(selectedText),
                toast: '已复制',
            },
            {
                label: '复制全部',
                disabled: !(bubble.innerText || bubble.textContent || '').trim(),
                run: () => navigator.clipboard.writeText(bubble.innerText || bubble.textContent || ''),
                toast: '已复制',
            },
            {
                label: '全选',
                disabled: !(bubble.innerText || bubble.textContent || '').trim(),
                run: async () => { _selectChatBubbleContents(bubble); },
            },
        ]);
    });

    document.addEventListener('mousedown', (e) => {
        if (!e.target.closest('#chatBubbleCtxMenu')) _hideChatBubbleContextMenu();
    });
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') _hideChatBubbleContextMenu();
    });
    window.addEventListener('blur', _hideChatBubbleContextMenu);
}

/** 保存气泡内容为 Markdown 文件到项目仓库 */
function saveChatBubbleToFile(btn) {
    const bubble = btn.closest('.chat-msg-content').querySelector('.chat-msg-bubble');
    const text = bubble ? (bubble.innerText || bubble.textContent) : '';
    if (!text.trim()) return;

    const ts = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
    const filename = `chat-export-${ts}.md`;
    const mdContent = `# AI 对话导出\n\n> 导出时间：${new Date().toLocaleString()}\n\n---\n\n${text.trim()}`;

    const blob = new Blob([mdContent], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);

    const orig = btn.innerHTML;
    btn.innerHTML = '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg> 已下载';
    btn.style.color = 'var(--success)';
    setTimeout(() => { btn.innerHTML = orig; btn.style.color = ''; }, 2000);
}

async function saveChatBubbleToRepo(btn) {
    const pid = projectState.currentProjectId || (typeof externalSessionsState.esState !== 'undefined' && externalSessionsState.esState.projectId) || '';
    if (!pid) return;
    const bubble = btn.closest('.chat-msg-content').querySelector('.chat-msg-bubble');
    const text = bubble ? (bubble.innerText || bubble.textContent) : '';
    if (!text.trim()) return;

    // 用时间戳生成文件名
    const ts = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
    const filename = `chat-export-${ts}.md`;
    const content = `# AI 对话导出\n\n> 导出时间：${new Date().toLocaleString()}\n\n---\n\n${text.trim()}`;

    btn.disabled = true;
    const orig = btn.innerHTML;
    btn.innerHTML = '⏳ 保存中...';

    try {
        const resp = await requestRaw(`${API}/projects/${pid}/chat/save-to-repo`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ filename: `docs/${filename}`, content, session_id: projectState.currentChatSessionId || null }),
        });
        if (!resp.ok) {
            const err = await resp.json().catch(() => ({}));
            throw new Error(err.detail || resp.statusText);
        }
        const result = await resp.json();
        btn.innerHTML = '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg> 已保存';
        refreshSessionMaterials();
        btn.style.color = 'var(--success)';
        showToast(`已保存到 ${result.path || filename}`, 'success');
        setTimeout(() => { btn.innerHTML = orig; btn.style.color = ''; btn.disabled = false; }, 3000);
    } catch (e) {
        showToast(`保存失败: ${e.message}`, 'error');
        btn.innerHTML = orig;
        btn.disabled = false;
    }
}

/** 用户确认"保存为项目文档"卡片 */
async function doConfirmSaveDoc(cardId) {
    const card = document.getElementById(cardId);
    if (!card) return;
    const projectId = card.dataset.projectId;
    const filename  = card.dataset.filename;
    const content   = card.dataset.content;
    if (!projectId || !filename || !content) { showToast('数据不完整', 'error'); return; }

    const btn = card.querySelector('.btn-primary');
    if (btn) { btn.disabled = true; btn.textContent = '⏳ 保存中...'; }

    try {
        const resp = await requestRaw(`${API}/projects/${projectId}/chat/save-to-repo`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ filename: `docs/${filename}`, content, session_id: projectState.currentChatSessionId || null }),
        });
        if (!resp.ok) {
            const err = await resp.json().catch(() => ({}));
            throw new Error(err.detail || resp.statusText);
        }
        const result = await resp.json();
        card.innerHTML = `<div class="action-title" style="color:var(--success);">✅ 已保存到 <code>${escapeHtml(result.path || 'docs/' + filename)}</code></div>`;
        refreshSessionMaterials();
        showToast(`文档已保存：docs/${filename}`, 'success');
    } catch (e) {
        const errMsg = e.message || '未知错误';
        showToast(`保存失败: ${errMsg}`, 'error');
        if (btn) { btn.disabled = false; btn.textContent = '💾 确认保存'; }
        // 在聊天里插入错误气泡，方便 AI 感知并协助解决
        const container = document.getElementById('chatMessages');
        if (container) {
            const errBubble = document.createElement('div');
            errBubble.className = 'chat-msg assistant';
            errBubble.innerHTML = `
                <div class="chat-msg-avatar" style="background:var(--error);color:var(--ads-c-fff);font-size:14px;">⚠</div>
                <div class="chat-msg-content">
                    <div class="chat-msg-bubble" style="background:rgba(239,68,68,0.08);border:1px solid rgba(239,68,68,0.3);">
                        <div style="font-weight:600;color:var(--error);margin-bottom:4px;">⚠️ Git Commit 失败</div>
                        <div style="font-size:13px;color:var(--text-secondary);">文件写入失败，代码未提交。<br>原因：${escHtml(errMsg)}</div>
                        <div style="margin-top:8px;font-size:12px;color:var(--text-muted);">你可以告诉 AI 助手这个错误，让它帮你排查。</div>
                    </div>
                    <div class="chat-msg-time">${formatTime(new Date().toISOString())}</div>
                </div>`;
            container.appendChild(errBubble);
            scrollChatToBottom();
        }
    }
}

/** 简易图片查看器（点图片全屏预览） */
function openChatImageViewer(src) {
    let overlay = document.getElementById('chatImgViewerOverlay');
    if (!overlay) {
        overlay = document.createElement('div');
        overlay.id = 'chatImgViewerOverlay';
        overlay.style.cssText = `position:fixed;inset:0;background:rgba(0,0,0,0.85);z-index:9999;display:flex;align-items:center;justify-content:center;cursor:zoom-out;`;
        overlay.onclick = () => overlay.remove();
        document.body.appendChild(overlay);
    }
    const img = document.createElement('img');
    img.src = src;
    img.alt = '图片预览';
    img.style.cssText = 'max-width:90vw;max-height:90vh;border-radius:8px;box-shadow:0 8px 40px rgba(0,0,0,0.6);';
    overlay.replaceChildren(img);
    overlay.style.display = 'flex';
}

/**
 * 格式化聊天内容（简单 Markdown 支持）
 */
/** 历史消息里【附件：name】后面跟着全文；气泡只留一行 📎，点开再看正文。 */
function _collapseInlineAttachments(text) {
    return String(text || '').replace(
        /【附件(?:路径)?[:：]([^\]]+)】(?:\r?\n[\s\S]*?)?(?=(?:\r?\n【附件(?:路径)?[:：])|$)/g,
        (_, name) => `📎 ${String(name).trim()}\n`
    );
}

function _chatBubbleDocChipHtml(controls, filename) {
    const name = String(filename || '').trim();
    if (!name) return '';
    const icon = (typeof _docChipIconText === 'function') ? _docChipIconText(name) : '📄';
    return `<span class="chat-doc-chip chat-bubble-doc-chip" data-attach-name="${escapeHtml(name)}" ${controls.click((event, node) => { event.preventDefault(); event.stopPropagation(); _openChatBubbleAttachment(node.dataset.attachName); })} title="打开 ${escapeHtml(name)}">`
        + `<span class="chat-doc-chip-icon">${escapeHtml(icon)}</span>`
        + `<span class="chat-doc-chip-name">${escapeHtml(name)}</span>`
        + `</span>`;
}

function _extractAttachedDocFromHistory(name) {
    const raw = String(name || '').trim();
    if (!raw) return '';
    const markers = [`【附件：${raw}】`, `【附件路径：${raw}】`, `【附件:${raw}】`];
    const haystacks = [];
    (typeof chatState.chatHistory !== 'undefined' ? chatState.chatHistory : []).forEach(m => {
        if (m && m.content) haystacks.push(String(m.content));
    });
    for (const text of haystacks) {
        let idx = -1, marker = '';
        for (const m of markers) {
            idx = text.indexOf(m);
            if (idx >= 0) { marker = m; break; }
        }
        if (idx < 0) continue;
        const nl = text.indexOf('\n', idx + marker.length);
        const bodyStart = nl < 0 ? idx + marker.length : nl + 1;
        const rest = text.slice(bodyStart);
        const next = rest.search(/\n【附件(?:路径)?[:：]/);
        const body = (next < 0 ? rest : rest.slice(0, next)).trim();
        if (body) return body;
    }
    return '';
}

function _previewAttachedDocText(filename, text) {
    if (typeof _ensureChatFilePane !== 'function') {
        showToast(filename, 'info');
        return;
    }
    const fullscreen = (typeof chatState.chatFullscreen !== 'undefined' && chatState.chatFullscreen)
        || document.body.classList.contains('chat-fullscreen');
    if (!fullscreen && typeof toggleChatFullscreen === 'function' && !projectState.currentProjectId) {
        toggleChatFullscreen();
    }
    const pane = _ensureChatFilePane();
    if (!pane) {
        showToast('无法打开附件预览', 'warning');
        return;
    }
    document.getElementById('chatPanelBody')?.classList.add('has-chat-files');
    const id = _chatFileTabId(filename);
    let tab = chatState.chatFileTabs.find(t => t.id === id);
    if (!tab) {
        tab = { id, path: filename, title: filename.replace(/\\/g, '/').split('/').pop() || filename, loaded: null, error: '' };
        chatState.chatFileTabs.push(tab);
    }
    tab.loaded = { kind: 'text', filename, content: String(text || '') };
    tab.error = '';
    _chatFileActive = tab.id;
    _renderChatFileTabs();
    _renderChatFileBody(tab);
}

async function _openChatBubbleAttachment(name) {
    const raw = String(name || '').trim();
    if (!raw) return;
    const cached = chatState.chatSentDocs[raw] || chatState.chatSentDocs[raw.replace(/\\/g, '/').split('/').pop()];
    if (cached && cached.kbId && typeof openKnowledgeDocViewer === 'function') {
        openKnowledgeDocViewer(cached.kbId, { fromChat: true, title: raw, filename: raw });
        return;
    }
    if (cached && cached.path && typeof openRepoFileFromChat === 'function') {
        openRepoFileFromChat(cached.path);
        return;
    }
    if (cached && cached.text) {
        _previewAttachedDocText(raw, cached.text);
        return;
    }
    try {
        const params = new URLSearchParams({ name: raw });
        if (projectState.currentProjectId) params.set('project_id', projectState.currentProjectId);
        const hit = await api(`/knowledge/index/lookup?${params}`);
        if (hit && hit.id) {
            openKnowledgeDocViewer(hit.id, {
                fromChat: true,
                title: hit.display_name,
                filename: hit.filename,
            });
            return;
        }
    } catch (e) { /* 不是知识库条目，继续 */ }
    if (/[\\\/]/.test(raw) || /^[A-Za-z]:/.test(raw)) {
        if (typeof openRepoFileFromChat === 'function') openRepoFileFromChat(raw);
        return;
    }
    const inline = _extractAttachedDocFromHistory(raw);
    if (inline) {
        _previewAttachedDocText(raw, inline);
        return;
    }
    if (!projectState.currentProjectId && typeof _openGlobalChatFile === 'function') {
        _openGlobalChatFile(raw);
        return;
    }
    showToast('打不开这份附件', 'warning');
}

function formatChatContent(controls, content, generated = null) {
    if (!content) return '';

    // 兜底：content 可能是数组/对象（tool_use 消息的多段 content），先转字符串
    if (typeof content !== 'string') {
        try { content = JSON.stringify(content); }
        catch { content = String(content); }
    }

    // 过滤掉残留的 [ACTION:...] ... [/ACTION] 块（后端已 clean，此为兜底）
    // 同时处理 token 截断导致未闭合的 [ACTION:...] 块
    content = content.replace(/\[ACTION:\w+\][\s\S]*?\[\/ACTION\]/g, '');
    content = content.replace(/\[ACTION:\w+\][\s\S]*$/g, '').trim();
    if (!content) return '';
    content = _collapseInlineAttachments(content);

    // 将服务端本地绝对路径替换为可访问的相对 URL
    // 先提取代码块占位保护，只对文本段做路径替换，避免破坏代码内容
    const _imgExts = /\.(png|jpg|jpeg|webp|gif|bmp)$/i;
    const _codeBlocks = [];
    // info string 放宽到 [^\n]*：除 ```lang 外还要接住 Cursor 的 ```起:止|路径 文件引用 fence
    content = content.replace(/(```[^\n]*\n[\s\S]*?```)/g, (m) => {
        _codeBlocks.push(m);
        return `\x02CB${_codeBlocks.length - 1}\x03`;
    });
    // 1. generated-images 目录 → /generated-images/ 静态路由
    content = content.replace(/[a-zA-Z]:[\\\/][^\s\)\]"']*\\generated-images\\([^\s\)\]"']+)/g,
        (_, fname) => '/generated-images/' + fname.replace(/\\/g, '/'));
    content = content.replace(/[a-zA-Z]:[\\\/][^\s\)\]"']*\/generated-images\/([^\s\)\]"']+)/g,
        (_, fname) => '/generated-images/' + fname);
    // 2. markdown 图片语法中的本地绝对路径 → /api/local-file?path=
    content = content.replace(/!\[([^\]]*)\]\(([a-zA-Z]:[\\\/][^)]+)\)/g, (m, alt, p) => {
        if (!_imgExts.test(p)) return m;
        return `![${alt}](/api/local-file?path=${encodeURIComponent(p)})`;
    });
    // 3. 裸本地图片路径 → ![图片]()
    content = content.replace(/(?<!\()((?:[a-zA-Z]:[\\\/])[^\s\])"',;]+\.(?:png|jpg|jpeg|webp|gif|bmp))(?!\))/gi, (m, p) => {
        return `![图片](/api/local-file?path=${encodeURIComponent(p)})`;
    });
    // 还原代码块
    content = content.replace(/\x02CB(\d+)\x03/g, (_, idx) => _codeBlocks[+idx] || '');

    let result = '';
    // 按代码块分割，逐段处理（fence info 放宽见上：普通 ```lang 和 Cursor ```起:止|路径 都要接住）
    const parts = content.split(/(```[^\n]*\n[\s\S]*?```)/g);

    for (let pi = 0; pi < parts.length; pi++) {
        const part = parts[pi];
        const codeBlockMatch = part.match(/^```([^\n]*)\n([\s\S]*?)```$/);
        if (codeBlockMatch) {
            const info = codeBlockMatch[1] || '';
            const code = codeBlockMatch[2];
            // Cursor 文件引用 fence：```792:848|path/to/file.cpp → Cursor 风格代码卡
            // 分隔符两种都收：| 和 :（实测 Cursor 导出里有 : 版本，漏了会掉进 buildCodeFileCard
            // 变成"代码片段"折叠卡——lang 塞整段 info，徽标全大写、无高亮、3 行折叠）
            const refMatch = info.match(/^(\d+):(\d+)[|:](.+)$/);
            if (refMatch) {
                result += buildCodeRefCard(controls, parseInt(refMatch[1], 10), parseInt(refMatch[2], 10), refMatch[3], code);
            } else {
                const lang = info;
            // 单行图片路径/URL：含 ✅❌ 前缀或裸路径，直接渲染为图片+文件名
            const trimmed = code.trim().replace(/^[✅❌✓×\s]+/, '').trim();
            const _imgExtsRe = /\.(png|jpg|jpeg|webp|gif|bmp)(\)|$)/i;
            const _isImgLine = !trimmed.includes('\n') && (
                _imgExtsRe.test(trimmed) ||
                (/!\[/.test(trimmed) && /\(https?:/.test(trimmed))
            );
            if (_isImgLine) {
                // 提取路径/URL
                let imgSrc = trimmed;
                const _mdMatch = trimmed.match(/!\[[^\]]*\]\(([^)]+)\)/);
                if (_mdMatch) {
                    imgSrc = _mdMatch[1];
                }
                if (generated && (_registerGeneratedImage(generated, imgSrc) || generated.has(_chatImageSource(imgSrc)))) continue;
                if (!_mdMatch && /^[a-zA-Z]:[\\\/]/.test(imgSrc)) {
                    // Windows 绝对路径
                    const inGenDir = imgSrc.replace(/\\/g, '/').includes('/generated-images/');
                    const fname = imgSrc.replace(/\\/g, '/').split('/').pop();
                    imgSrc = inGenDir
                        ? '/generated-images/' + fname
                        : `/api/local-file?path=${encodeURIComponent(imgSrc)}`;
                }
                imgSrc = _chatImageSource(imgSrc);
                const fname = trimmed.replace(/\\/g, '/').split('/').pop().split('?')[0];
                result += `<div style="margin:6px 0;">
                    <img src="${escapeHtml(imgSrc)}" alt="${escapeHtml(fname)}"
                         style="max-width:100%;border-radius:8px;cursor:pointer;display:block;margin-bottom:4px;"
                         ${controls.bind({click: () => { if (imgSrc) window.open(imgSrc, '_blank', 'noopener'); }, error: (_event, node) => { node.style.display = 'none'; }})}>
                    <a href="#" title="${escapeHtml(trimmed)}"
                       data-filepath="${escapeHtml(trimmed)}"
                       ${controls.click((event, node) => { event.preventDefault(); _openLocalImageFile(node.dataset.filepath); })}
                       style="font-size:11px;color:var(--accent);font-family:monospace;">📂 ${escapeHtml(fname)}</a>
                </div>`;
                } else {
                    const looksLikeMarkdown = !lang && /^(#{1,3} |[*-] )/m.test(code);
                    result += looksLikeMarkdown ? _renderMarkdownText(controls, code, generated) : buildCodeFileCard(controls, lang, code);
                }
            }
        } else {
            // 代码块相邻的文本部分：去掉首尾多余换行，避免代码卡前后大量空白
            let txt = part;
            const prevIsCode = pi > 0 && parts[pi-1].startsWith('```');
            const nextIsCode = pi < parts.length-1 && parts[pi+1].startsWith('```');
            if (prevIsCode) txt = txt.replace(/^\n+/, '');
            if (nextIsCode) txt = txt.replace(/\n+$/, '');
            // 连续 3+ 换行压成 2 个
            txt = txt.replace(/\n{3,}/g, '\n\n');
            result += _renderMarkdownText(controls, txt, generated);
        }
    }
    return result;
}

/** 将 Markdown 文本渲染成 HTML（支持标题/列表/加粗/行内代码/分割线/表格） */
function _renderMarkdownText(controls, text, generated) {
    // 合并被换行截断的 ![alt](url 被折行 query-string) 情况
    // 如：![x](https://foo.png\n?q-sign=...) → 拼成完整的 ![x](https://foo.png?q-sign=...)
    text = text.replace(/(\!\[[^\]]*\]\([^\)]*)\n(\?[^\)]*\))/g, '$1$2');
    // 过滤纯 CDN query-string 行（?q-sign-algorithm=... 独立成行，无实际意义）
    text = text.replace(/^(\?q-sign-algorithm=[^\n]*)\n?/gm, '');

    const lines = text.split('\n');
    let html = '';
    let inList = false;

    for (let i = 0; i < lines.length; i++) {
        const raw = lines[i];
        const escaped = escapeHtml(raw);

        // 标题 ###
        const headMatch = raw.match(/^(#{1,3})\s+(.+)/);
        if (headMatch) {
            if (inList) { html += '</ul>'; inList = false; }
            const level = headMatch[1].length + 2;
            const hTag = `h${Math.min(level, 5)}`;
            const hContent = _inlineFormat(controls, escapeHtml(headMatch[2]), generated);
            html += `<${hTag} class="chat-md-h${headMatch[1].length}">${hContent}</${hTag}>`;
            continue;
        }

        // Markdown 表格：以 | 开头，下一行是分隔行（|---|）
        if (raw.trim().startsWith('|') && i + 1 < lines.length && /^\|[\s\-|:]+\|/.test(lines[i + 1])) {
            if (inList) { html += '</ul>'; inList = false; }

            // 收集连续的表格行
            const tableLines = [];
            while (i < lines.length && lines[i].trim().startsWith('|')) {
                tableLines.push(lines[i]);
                i++;
            }
            i--; // 回退一行（外层循环会 i++）

            const parseRow = (line) =>
                line.trim().replace(/^\||\|$/g, '').split('|').map(c => c.trim());

            const headers = parseRow(tableLines[0]);
            // tableLines[1] 是分隔行，跳过
            const bodyRows = tableLines.slice(2);

            let tHtml = '<div class="chat-md-table-wrap"><table class="chat-md-table"><thead><tr>';
            headers.forEach(h => {
                tHtml += `<th>${_inlineFormat(controls, escapeHtml(h), generated)}</th>`;
            });
            tHtml += '</tr></thead><tbody>';
            bodyRows.forEach(rowLine => {
                if (!rowLine.trim() || /^\|[\s\-|:]+\|/.test(rowLine)) return; // 跳过空行/分隔行
                const cells = parseRow(rowLine);
                tHtml += '<tr>';
                cells.forEach(c => { tHtml += `<td>${_inlineFormat(controls, escapeHtml(c), generated)}</td>`; });
                tHtml += '</tr>';
            });
            tHtml += '</tbody></table></div>';
            html += tHtml;
            continue;
        }

        // 列表项 - / * / 数字.
        const listMatch = raw.match(/^(\s*)[*\-]\s+(.+)/) || raw.match(/^(\s*)\d+\.\s+(.+)/);
        if (listMatch) {
            if (!inList) { html += '<ul class="chat-md-list">'; inList = true; }
            html += `<li>${_inlineFormat(controls, escapeHtml(listMatch[2]), generated)}</li>`;
            continue;
        }

        // 非列表行
        if (inList) { html += '</ul>'; inList = false; }

        // 气泡附件芯片：📎 filename（发送时写入；历史里【附件】会先折叠成这一行）
        const attachMatch = raw.match(/^📎\s+(.+)$/);
        if (attachMatch) {
            html += _chatBubbleDocChipHtml(controls, attachMatch[1].trim()) + '<br>';
            continue;
        }

        // 分割线
        if (/^[-*_]{3,}$/.test(raw.trim())) {
            html += '<hr class="chat-md-hr">';
            continue;
        }

        // 空行（连续空行只加一个 br，避免大量空白）
        if (!raw.trim()) {
            if (!html.endsWith('<br>')) html += '<br>';
            continue;
        }

        // 普通文本行
        html += _inlineFormat(controls, escaped, generated) + '<br>';
    }

    if (inList) html += '</ul>';
    return html;
}

/** 聊天内容可点击打开的文件扩展名 */
const _CHAT_FILE_EXT =
    'cpp|cxx|cc|h|hpp|hxx|c|cs|py|pyi|ts|tsx|js|jsx|mjs|cjs|go|rs|java|kt|kts|swift|lua|' +
    'ini|cfg|conf|json|ya?ml|md|markdown|txt|xml|html?|css|scss|less|vue|svelte|toml|' +
    'cmake|gd|tscn|tres|shader|hlsl|glsl|usf|ush|bat|cmd|ps1|sh|bash|zsh|sql|proto|' +
    'uproject|uplugin|uasset|umap|Build\\.cs|Target\\.cs|csproj|sln|plist|' +
    'gitignore|editorconfig|env|rc|' +
    'glb|gltf|webp|png|jpe?g|gif|bmp|svg|ico';

function _stripPathNoise(s) {
    return String(s || '').trim()
        .replace(/^['"`]+|['"`]+$/g, '')
        .replace(/[.,;:!?）】\]]+$/g, '')
        .replace(/:\d+(?::\d+)?$/, '')
        .replace(/\(\d+\)$/, '');
}

function _isClickableFilePath(s) {
    const t = _stripPathNoise(s);
    if (!t || t.length < 3 || t.length > 300) return false;
    if (/^(https?:|mailto:|data:|#|\/api\/)/i.test(t)) return false;
    if (t.includes('://')) return false;
    if (!(new RegExp(`\\.(?:${_CHAT_FILE_EXT})$`, 'i')).test(t)) return false;
    if (/[\\\/]/.test(t)) return true;
    return /^[\w.\-]+\.\w+$/.test(t) && /[a-zA-Z]/.test(t);
}

/** 把已转义的文本还原，供识别原文里的记号 */
function _chatRawText(text) {
    const entities = {'&amp;':'&', '&lt;':'<', '&gt;':'>', '&quot;':'"', '&#39;':"'"};
    return text.replace(/&(?:amp|lt|gt|quot|#39);/g, entity => entities[entity]);
}

/** 文件类型 → 徽标配色类别（css 里按 data-kind 上色） */
function _chatFileKind(path) {
    const ext = String(path || '').split('.').pop().toLowerCase();
    if (['cpp', 'cxx', 'cc', 'c', 'h', 'hpp', 'hxx'].includes(ext)) return 'cpp';
    if (ext === 'cs') return 'cs';
    if (ext === 'py' || ext === 'pyi') return 'py';
    if (['ts', 'tsx', 'js', 'jsx', 'mjs', 'cjs', 'vue'].includes(ext)) return 'js';
    if (['uasset', 'umap', 'uproject', 'uplugin'].includes(ext)) return 'ue';
    if (['png', 'jpg', 'jpeg', 'webp', 'gif', 'bmp', 'svg', 'ico', 'glb', 'gltf'].includes(ext)) return 'img';
    if (ext === 'md' || ext === 'markdown') return 'md';
    return 'file';
}

const _CHAT_FILE_ICON = { cpp: 'C++', cs: 'C#', py: 'PY', js: 'JS', ue: 'UE', img: 'IMG', md: 'MD', file: 'F' };

/** 文件引用芯片：类型徽标 + 文件名（pathOnly 是已规范的 / 分隔路径） */
function _chatFileChipHtml(pathOnly) {
    const ext = String(pathOnly).split('.').pop().toLowerCase();
    const kind = _chatFileKind(pathOnly);
    const icon = kind === 'js' && /^tsx?$/.test(ext) ? 'TS' : _CHAT_FILE_ICON[kind];
    const name = pathOnly.slice(pathOnly.lastIndexOf('/') + 1) || pathOnly;
    return `<span class="chat-file-chip">`
        + `<span class="chat-file-chip-icon" data-kind="${kind}">${icon}</span>`
        + `<span class="chat-file-chip-name">${escapeHtml(name)}</span>`
        + `</span>`;
}

/** 生成可点击文件锚点：图标 + 文件名，悬停提示完整路径（rawPath 已转义） */
function _chatFileAnchor(controls, rawPath) {
    const pathOnly = _stripPathNoise(_chatRawText(rawPath)).replace(/\\/g, '/');
    if (!pathOnly) return escapeHtml(rawPath);
    // 只有文件名、没有目录：渲染时不知道完整路径，悬停 / 点击时去项目里查
    const bare = !pathOnly.includes('/');
    const bound = controls.bind({
        ...(bare ? { pointerover: (_event, node) => { _resolveBareChatFileLink(node); } } : {}),
        click: async (event, node) => {
            event.preventDefault();
            event.stopPropagation();
            if (bare) await _resolveBareChatFileLink(node);
            const target = node.dataset.filePath || pathOnly;
            if (bare && node.dataset.missing === '1') {
                showToast(`当前项目里没找到 ${target}，无法打开`, 'warning');
                return;
            }
            openRepoFileFromChat(target);
        },
    });
    return `<a class="chat-file-link" href="#" draggable="true" data-file-path="${escapeHtml(pathOnly)}" ${bound} title="${escapeHtml(pathOnly)}">${_chatFileChipHtml(pathOnly)}</a>`;
}

/** 当前项目里按文件名搜索的接口（跟随工作区当前所在的仓库 / 插件目录），没有可搜的仓库时返回空串 */
function _chatProjectSearchUrl(query) {
    const pid = projectState.currentProjectId;
    if (!pid) return '';
    const q = `?q=${encodeURIComponent(query)}`;
    const tab = repoState.repoVcsTab || '';
    if (tab.startsWith('root:')) {
        const root = (repoState.workspaceRoots || []).find(r => r.id === tab.slice(5));
        return root && root.available !== false
            ? `/projects/${pid}/workspace-roots/${encodeURIComponent(root.id)}/search${q}`
            : '';
    }
    return repoState.repoCurrentKey
        ? `/projects/${pid}/repos/${encodeURIComponent(repoState.repoCurrentKey)}/search${q}`
        : '';
}

/** 只有文件名的文件 → 项目里的真实相对路径。按项目缓存；path 为 null 表示没找到 */
const _chatBareFileCache = new Map();

async function _searchBareChatFile(name) {
    const key = `${projectState.currentProjectId}|${repoState.repoVcsTab || ''}|${repoState.repoCurrentKey || ''}|${name.toLowerCase()}`;
    if (!_chatBareFileCache.has(key)) _chatBareFileCache.set(key, _lookupBareChatFile(name));
    return _chatBareFileCache.get(key);
}

async function _lookupBareChatFile(name) {
    const none = { path: null, count: 0 };
    const url = _chatProjectSearchUrl(name);
    if (!url) return none;
    try {
        const data = await api(url);
        // 搜索是子串匹配：只要 basename 完全相同的，别把 Foo.cpp 算成 XFoo.cpp
        const lower = name.toLowerCase();
        const paths = [...new Set((data?.entries || [])
            .filter(e => e.type === 'file'
                && String(e.path || '').replace(/\\/g, '/').split('/').pop().toLowerCase() === lower)
            .map(e => String(e.path).replace(/\\/g, '/')))];
        return { path: paths[0] || null, count: paths.length };
    } catch {
        return none;
    }
}

const _chatBareLinkJobs = new WeakMap();

/** 把只有文件名的文件链接补全成真实路径（更新 data-file-path 和悬停提示）。返回查到的路径或 null */
function _resolveBareChatFileLink(node) {
    let job = _chatBareLinkJobs.get(node);
    if (!job) {
        const name = String(node.dataset.filePath || '');
        // 没有当前项目时无从查起，保持原样（走无项目的打开回退）
        const lookup = name && !name.includes('/') && projectState.currentProjectId;
        job = lookup ? _settleBareChatFileLink(node, name) : Promise.resolve(null);
        _chatBareLinkJobs.set(node, job);
    }
    return job;
}

async function _settleBareChatFileLink(node, name) {
    const found = await _searchBareChatFile(name);
    // 等待期间链接已被别处补全 / 改写
    if (node.dataset.filePath !== name) return node.dataset.filePath;
    if (!found.path) {
        node.dataset.missing = '1';
        node.title = `${name}（当前项目里没找到这个文件）`;
        return null;
    }
    node.dataset.filePath = found.path;
    node.title = found.count > 1 ? `${found.path}（另有 ${found.count - 1} 个同名文件，打开的是第一个）` : found.path;
    return found.path;
}

/** 在纯文本（无 HTML 标签）中把路径变成链接 */
function _linkifyBareFilePaths(controls, text) {
    if (!text) return text;
    const re = new RegExp(
        `(?<![\\w@])(` +
        `(?:[A-Za-z]:[\\\\/]|\\.{0,2}[\\\\/])?` +
        `(?:[\\w.\\-]+[\\\\/])+` +
        `[\\w.\\-]+\\.(?:${_CHAT_FILE_EXT})` +
        `(?:\\(\\d+\\)|:\\d+(?::\\d+)?)?` +
        `)(?![\\w./])`,
        'gi'
    );
    return text.replace(re, (match) => {
        if (!_isClickableFilePath(match)) return match;
        return _chatFileAnchor(controls, match);
    });
}

/** 行内格式：加粗 / 斜体 / 行内代码 / 图片 / 可点击文件路径 / 知识库链接 */
function _chatImageSource(value) {
    try {
        const url = new URL(value, document.baseURI);
        return ['http:', 'https:'].includes(url.protocol) ? url.href : '';
    } catch { return ''; }
}

function generatedToolImages(step) {
    if (step?.success === false || step?.error) return [];
    let result = step?.result;
    if (typeof result === 'string') {
        if (!result.includes('image_gen_tool_result')) return [];
        try { result = JSON.parse(result); } catch { return []; }
    }
    return result?.type === 'image_gen_tool_result' && Array.isArray(result.images) ? result.images : [];
}

function _registerGeneratedImage(images, value, toolOutput = false) {
    if (typeof value !== 'string' || !value.trim()) return false;
    value = value.trim();
    if (/^https?:\/\//i.test(value)) {
        const src = toolOutput && _chatImageSource(value);
        if (src && !images.has(src)) images.set(src, { name: '生成图片', sources: [src] });
        return !!src;
    }
    const path = value.replace(/\\/g, '/').replace(/\/+/g, '/');
    const projectId = projectState.currentProjectId;
    const root = (projectState.currentProject?.git_repo_path
        || window._projectList?.find(p => p.id === projectId)?.git_repo_path || '')
        .replace(/\\/g, '/').replace(/\/$/, '');
    const windowsRoot = /^[a-z]:\//i.test(root);
    const inProject = root && (windowsRoot ? path.toLowerCase().startsWith(root.toLowerCase() + '/') : path.startsWith(root + '/'));
    const generatedPath = path.match(/(?:^|\/)(generated-images\/.+)$/i)?.[1];
    if (!generatedPath && !(toolOutput && inProject)) return false;
    let rel = inProject ? path.slice(root.length + 1) : generatedPath;
    const staticRef = !toolOutput && path.startsWith('/generated-images/');
    if (staticRef) {
        try { rel = decodeURIComponent(rel); } catch { return false; }
    }
    const segments = rel.split('/');
    if (segments.some(p => !p || /^\.\.?\s*$/.test(p) || /[\\:\x00-\x1f]/.test(p))) return false;
    if (!/\.(?:png|jpe?g|webp|gif|bmp)$/i.test(rel)) return false;

    const sources = [];
    // Worktree outputs and the ADS static directory are separate on some installs.
    const local = root && (inProject || !toolOutput) ? root + '/' + rel : '';
    if (local) sources.push('/api/local-file?path=' + encodeURIComponent(local));
    if (rel.startsWith('generated-images/')) {
        const staticUrl = '/' + segments.map(encodeURIComponent).join('/');
        if (staticRef) sources.unshift(staticUrl);
        else sources.push(staticUrl);
    }
    if (!sources.length) return false;
    const existing = images.get(rel);
    if (existing) existing.sources = [...new Set([...existing.sources, ...sources])];
    else images.set(rel, { name: segments.at(-1), sources });
    return true;
}

function formatAssistantChatContent(controls, content, toolImages = []) {
    const images = new Map();
    for (const image of toolImages) {
        const path = typeof image === 'string' ? image : image?.localPath;
        if (!_registerGeneratedImage(images, path, true)) _registerGeneratedImage(images, image?.url, true);
    }
    const html = formatChatContent(controls, content, images);
    if (!images.size) return html;
    return html + `<div class="chat-generated-images" aria-label="生成图片">${[...images.values()].map(({ name, sources }) => {
        let idx = 0;
        return `<button class="chat-generated-image" type="button" title="查看 ${escapeHtml(name)}"
                    ${controls.click((_event, node) => openChatImageViewer(node.querySelector('img').currentSrc))}>
            <img src="${escapeHtml(sources[0])}" alt="${escapeHtml(name)}" loading="lazy" decoding="async" ${controls.bind({
                error: (_event, node) => {
                    if (++idx < sources.length) node.src = sources[idx];
                    else node.closest('button').hidden = true;
                },
            })}>
        </button>`;
    }).join('')}</div>`;
}

// 先识别原文里的片段，再分别生成节点标记；不对已经生成的属性或链接二次替换。
function _inlineFormat(controls, escaped, generated) {
    const raw = _chatRawText(escaped);
    const token = /`([^`\n]+)`|!\[([^\]]*)\]\(([^)]+)\)|\[([^\]]+)\]\(ads-kb:(?:\/\/?)?(\d+)\)|\*\*([^*]+)\*\*|\*([^*]+)\*|https?:\/\/[^\s<>"'\]\x01\x02\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]+/gi;
    const plain = text => _linkifyBareFilePaths(controls, escapeHtml(text));
    const result = [];
    let cursor = 0;
    for (const match of raw.matchAll(token)) {
        result.push(plain(raw.slice(cursor, match.index)));
        cursor = match.index + match[0].length;
        const [, code, alt, src, label, id, bold, italic] = match;
        if (code !== undefined) {
            if (generated) _registerGeneratedImage(generated, code);
            const html = `<code class="chat-inline-code">${escapeHtml(code)}</code>`;
            if (_isClickableFilePath(code)) result.push(_chatFileAnchor(controls, escapeHtml(code)));
            else if (_isKnowledgeDocRef(code)) {
                const ref = _stripPathNoise(code);
                result.push(`<a class="chat-kb-link" href="#" draggable="true" data-kb-ref="${escapeHtml(ref)}" ${controls.click(event => { event.preventDefault(); event.stopPropagation(); openKnowledgeDocFromChat(ref); })} title="打开知识库文档">${html}</a>`);
            } else if (/^https?:\/\/[^\s]+$/i.test(code)) {
                result.push(`<code class="chat-inline-code">${_chatUrlAnchor(controls, code)}</code>`);
            } else result.push(html);
        } else if (src !== undefined) {
            if (generated && (_registerGeneratedImage(generated, src) || generated.has(_chatImageSource(src)))) continue;
            const imageUrl = _chatImageSource(src);
            result.push(imageUrl
                ? `<img src="${escapeHtml(imageUrl)}" alt="${escapeHtml(alt)}" class="chat-md-img" style="max-width:100%;border-radius:6px;margin:4px 0;cursor:pointer;" ${controls.bind({click: () => window.open(imageUrl, '_blank', 'noopener'), error: (_event, node) => { node.hidden = true; node.style.display = 'none'; }})}>`
                : escapeHtml(alt));
        } else if (id !== undefined) {
            result.push(`<a class="chat-kb-link" href="#" draggable="true" data-kb-id="${id}" data-kb-title="${escapeHtml(label)}" ${controls.click(event => { event.preventDefault(); event.stopPropagation(); openKnowledgeDocFromChat(id); })} title="打开知识库文档 #${id}">${escapeHtml(label)}</a>`);
        } else if (bold !== undefined || italic !== undefined) {
            const tag = bold !== undefined ? 'strong' : 'em';
            result.push(`<${tag}>${_inlineFormat(controls, escapeHtml(bold ?? italic), generated)}</${tag}>`);
        } else {
            result.push(_chatUrlAnchor(controls, match[0]));
        }
    }
    return result.join('') + plain(raw.slice(cursor));
}

function _chatUrlAnchor(controls, match) {
    let url = match.replace(/[.,;:!?]+$/, '');
    const opens = (url.match(/\(/g) || []).length;
    let closes = (url.match(/\)/g) || []).length;
    while (closes > opens && url.endsWith(')')) { url = url.slice(0, -1); closes--; }
    if (!/^https?:\/\/\S+$/i.test(url)) return escapeHtml(match);
    const href = escapeHtml(url);
    const label = escapeHtml(url.length > 130 ? url.slice(0, 127) + '…' : url);
    return `<a class="chat-url-link" href="${href}" ${controls.click(event => { event.preventDefault(); event.stopPropagation(); openWebTabFromChat(url); })} title="在网页 Tab 中打开 ${href}">${label}</a>${escapeHtml(match.slice(url.length))}`;
}

/** 是否像知识库文档引用（反引号标题可点开） */
function _isKnowledgeDocRef(s) {
    const t = _stripPathNoise(s);
    if (!t || t.length < 2 || t.length > 160) return false;
    if (/^(https?:|mailto:|data:|#|\/api\/|ads-kb:)/i.test(t)) return false;
    if (_isClickableFilePath(t) && /[\\\/]/.test(t)) return false; // 仓库路径留给文件链接
    if (/^(sys_docs__|sys_devnotes__)/i.test(t)) return true;
    if (/\.md$/i.test(t) && !/[\\\/]/.test(t)) return true;
    // 中文文档标题（可含英文/下划线），排除常见工具名
    if (/[\u4e00-\u9fff]/.test(t)
        && !/[\s{}()=<>]/.test(t)
        && !/^(确认|创建|暂停|恢复|关闭|搜索|打开)/.test(t)
        && (t.includes('_') || t.length >= 4)) {
        return true;
    }
    return false;
}

/** 从聊天打开知识库文档（id 或文件名/显示名） */
async function openKnowledgeDocFromChat(ref) {
    const raw = String(ref || '').trim();
    if (!raw) return;
    try {
        if (/^\d+$/.test(raw)) {
            openKnowledgeDocViewer(parseInt(raw, 10), { fromChat: true });
            return;
        }
        const params = new URLSearchParams({ name: raw });
        if (projectState.currentProjectId) params.set('project_id', projectState.currentProjectId);
        const hit = await api(`/knowledge/index/lookup?${params}`);
        if (hit?.id) {
            openKnowledgeDocViewer(hit.id, {
                fromChat: true,
                title: hit.display_name,
                filename: hit.filename,
            });
            return;
        }
        showToast('未找到对应知识库文档', 'warning');
    } catch (e) {
        showToast(`打开失败: ${e.message}`, 'error');
    }
}

/** 知识库页 / 会话共用：在主舞台打开同一查看器 */
function openKnowledgeDocViewer(docId, opts = {}) {
    const id = parseInt(docId, 10);
    if (!id) return;
    if (typeof _exitChatFullscreenSoft === 'function') _exitChatFullscreenSoft();

    const openTab = () => {
        if (typeof adsShell === 'undefined') {
            _previewKnowledgeIndexModal(id);
            return;
        }
        if (opts.fromChat) {
            try { adsShell.openRight({ tab: 'chat' }); } catch {}
            try { adsShell.remountChatToWorkbench(); } catch {}
        }
        adsShell.openMain({
            type: 'knowledge',
            docId: id,
            title: opts.title,
            filename: opts.filename,
        });
    };

    if (typeof adsShell !== 'undefined' && adsShell.isProjectShell()) {
        openTab();
        return;
    }
    if (projectState.currentProjectId) {
        try { showProjectDetail(projectState.currentProjectId); } catch {}
        setTimeout(openTab, 280);
        return;
    }
    _previewKnowledgeIndexModal(id);
}

/** 生成可折叠的代码文件卡片 */
function buildCodeFileCard(controls, lang, code) {
    // 統一換行符（Windows \r\n → \n），去掉首尾空行
    code = code.replace(/\r\n/g, '\n').replace(/\r/g, '\n');
    code = code.replace(/^\n+/, '').replace(/\n+$/, '');
    const lines = code.split('\n');
    const lineCount = lines.length;
    const cardId = 'cfc_' + Math.random().toString(36).slice(2, 9);

    // 尝试从代码注释里提取真实文件路径（不含 lang 兜底）
    const detectedFile = guessFileName(code, null);   // 传 null 跳过 lang 兜底

    // 语言标签
    const langLabel = lang ? lang.toUpperCase() : 'CODE';
    const langIcon = getFileIcon(lang);

    // 显示名：有真实文件名就用，否则用"代码片段"
    const displayName = detectedFile || '代码片段';

    // 预览：取前 3 条非空行（跳过空行，避免代码顶部/底部出现大块空白）
    const previewLines = lines.slice(0, 3).join('\n');   // 保留原始前3行（含空行）
    const hiddenCount = Math.max(0, lineCount - 3);

    // 完整代码（转义）
    const fullEscaped = escapeHtml(code);

    // 仓库按钮：只在检测到真实文件路径时显示
    const repoLinkHtml = detectedFile
        ? `<button class="code-card-repo-btn" draggable="true" data-file-path="${escapeHtml(detectedFile)}" ${controls.click(() => openRepoFileFromChat(detectedFile))} title="在仓库中打开">📂 仓库</button>`
        : '';

    // 預計算 preview 高度，style 寫死避免 flex 父容器撐高
    // 19.2 = font-size(12) * line-height(1.6)；+16 buffer for rounding/font
    const previewLineCount = previewLines.split('\n').length;
    const previewH = Math.ceil(previewLineCount * 19.2 + 14 + (hiddenCount > 0 ? 32 : 0) + 6);

    return `<div class="code-file-card" id="${cardId}">
    <div class="code-card-header" ${controls.click(() => toggleCodeCard(cardId))}>
        <div class="code-card-left">
            <span class="code-card-arrow" id="${cardId}_arrow">▶</span>
            <span class="code-card-icon">${langIcon}</span>
            <span class="code-card-filename">${escapeHtml(displayName)}</span>
            <span class="code-card-badge">${escapeHtml(langLabel)}</span>
            <span class="code-card-lines">${lineCount} 行</span>
        </div>
        <div class="code-card-right" ${controls.click(event => event.stopPropagation())}>
            ${repoLinkHtml}
            <button class="code-card-copy-btn" ${controls.click(() => copyCodeCard(cardId))} title="复制代码">⎘</button>
        </div>
    </div>
    <div class="code-card-preview" id="${cardId}_preview" style="height:${previewH}px">${
      '<div class="code-card-lines">'
      + previewLines.split('\n').map(l => `<div class="code-card-line">${escapeHtml(l)}</div>`).join('')
      + '</div>'
      + (hiddenCount > 0 ? `<div class="code-card-more">…还有 ${hiddenCount} 行，点击展开</div>` : '')
    }</div>
    <div class="code-card-full" id="${cardId}_full"><pre class="code-card-pre"><code class="language-${escapeHtml(lang)}">${fullEscaped}</code></pre></div>
</div>`;
}

// Cursor 文件引用 fence 用：扩展名 → [hljs 语言, 显示名]
const _REF_EXT_LANG = {
    py: ['python', 'Python'], js: ['javascript', 'JavaScript'], ts: ['typescript', 'TypeScript'],
    jsx: ['javascript', 'JavaScript'], tsx: ['typescript', 'TypeScript'],
    html: ['html', 'HTML'], css: ['css', 'CSS'], scss: ['scss', 'SCSS'],
    json: ['json', 'JSON'], md: ['markdown', 'Markdown'], yml: ['yaml', 'YAML'], yaml: ['yaml', 'YAML'],
    toml: ['ini', 'TOML'], ini: ['ini', 'INI'], sh: ['bash', 'Shell'], bash: ['bash', 'Shell'],
    ps1: ['powershell', 'PowerShell'], sql: ['sql', 'SQL'], go: ['go', 'Go'], rs: ['rust', 'Rust'],
    java: ['java', 'Java'], c: ['c', 'C'], h: ['cpp', 'C++'], cpp: ['cpp', 'C++'],
    cc: ['cpp', 'C++'], hpp: ['cpp', 'C++'], cs: ['csharp', 'C#'], php: ['php', 'PHP'],
    rb: ['ruby', 'Ruby'], swift: ['swift', 'Swift'], kt: ['kotlin', 'Kotlin'],
    xml: ['xml', 'XML'], lua: ['lua', 'Lua'],
};

/** Cursor 文件引用 fence（```起:止|相对路径）→ Cursor 风格代码卡：
 *  头部 = 语言徽标 + 文件名 + 行号范围，正文 = hljs 高亮代码，不折叠。 */
function buildCodeRefCard(controls, startLine, endLine, path, code) {
    code = (code || '').replace(/\r\n/g, '\n').replace(/\r/g, '\n')
        .replace(/^\n+/, '').replace(/\n+$/, '');
    const fname = path.split(/[\\/]/).pop() || path;
    const ext = (fname.match(/\.([a-zA-Z0-9]+)$/) || [])[1] || '';
    const meta = _REF_EXT_LANG[ext.toLowerCase()] || null;
    const lang = meta ? meta[0] : '';
    const label = meta ? meta[1] : (ext ? ext.toUpperCase() : 'CODE');
    const lineLabel = startLine === endLine ? 'Ln ' + startLine : `Ln ${startLine}-${endLine}`;

    let codeHtml;
    try {
        if (lang && window.hljs) {
            codeHtml = hljs.highlight(code, { language: lang, ignoreIllegals: true }).value;
        } else {
            codeHtml = window.hljs ? hljs.highlightAuto(code).value : escapeHtml(code);
        }
    } catch (e) {
        codeHtml = escapeHtml(code);
    }

    // 模板必须压成单行：气泡是 white-space:pre-wrap，模板里的换行缩进会原样渲染成大段空白
    return `<div class="chat-code-ref"><div class="chat-code-ref-head"><span class="chat-code-ref-lang">${escapeHtml(label)}</span><span class="chat-code-ref-file" draggable="true" data-file-path="${escapeHtml(path)}" title="${escapeHtml(path)} ${escapeHtml(lineLabel)}（点击跳转并高亮）" ${controls.click(() => openRepoFileFromChat(path, startLine, endLine))}>${escapeHtml(fname)}</span><span class="chat-code-ref-lines">${escapeHtml(lineLabel)}</span></div><pre class="chat-code-ref-pre"><code>${codeHtml}</code></pre></div>`;
}

/** 根据代码内容猜测文件名 */
function guessFileName(code, lang) {
    // 匹配常见注释模式：# filename.py  /  // filename.js  / /* filename */
    const patterns = [
        /^#\s*([\w\-./]+\.\w+)/m,
        /^\/\/\s*([\w\-./]+\.\w+)/m,
        /^\/\*\s*([\w\-./]+\.\w+)/m,
        /filename[:\s]+([\w\-./]+\.\w+)/i,
        /文件[名：:]\s*([\w\-./]+\.\w+)/,
    ];
    for (const pat of patterns) {
        const m = code.match(pat);
        if (m) return m[1];
    }
    // 从语言推断默认扩展名
    const extMap = {
        python: 'py', py: 'py', javascript: 'js', js: 'js',
        typescript: 'ts', ts: 'ts', html: 'html', css: 'css',
        bash: 'sh', sh: 'sh', sql: 'sql', json: 'json',
        yaml: 'yml', yml: 'yml', go: 'go', rust: 'rs',
        java: 'java', cpp: 'cpp', c: 'c',
    };
    return extMap[lang] ? `snippet.${extMap[lang]}` : null;
}

/** 展开/收起代码卡片 */
function toggleCodeCard(cardId) {
    const preview = document.getElementById(cardId + '_preview');
    const full = document.getElementById(cardId + '_full');
    const arrow = document.getElementById(cardId + '_arrow');
    const card = document.getElementById(cardId);
    if (!preview || !full) return;

    const isExpanded = full.classList.contains('visible');
    if (isExpanded) {
        full.classList.remove('visible');
        preview.style.display = 'block';
        arrow.textContent = '▶';
        card.classList.remove('expanded');
    } else {
        preview.style.display = 'none';
        full.classList.add('visible');
        arrow.textContent = '▼';
        card.classList.add('expanded');
        // 展开时对 <code> 做语法高亮（不操作 <pre>，避免改变结构撑高预览区）
        const codeEl = full.querySelector('pre > code');
        if (codeEl && window.hljs && !codeEl.dataset.highlighted) {
            codeEl.dataset.highlighted = '1';
            hljs.highlightElement(codeEl);
        }
    }
}

/** 复制代码卡片内容 */
function copyCodeCard(cardId) {
    const full = document.getElementById(cardId + '_full');
    const preview = document.getElementById(cardId + '_preview');
    const raw = full?.querySelector('pre')?.textContent
        || preview?.querySelector('pre')?.textContent
        || '';
    navigator.clipboard.writeText(raw).then(() => showToast('已复制', 'success'))
        .catch(() => showToast('复制失败', 'warning'));
}

/** 把聊天里的路径规范成仓库相对路径。
 *  项目外的绝对路径保持原样：引擎文件裁到第一个 /Source/ 会变成仓库里不存在的
 *  Source/Runtime/...，主舞台就报「文件不存在」。那种路径交给工作区根匹配。 */
function _normalizeChatFilePath(filePath) {
    let path = String(filePath || '').trim().replace(/\\/g, '/');
    path = path.replace(/^['"`]+|['"`]+$/g, '');
    path = path.replace(/[.,;:!?）】\]]+$/g, '');
    path = path.replace(/:\d+(?::\d+)?$/, '').replace(/\(\d+\)$/, '');
    if (!path) return '';

    const roots = [projectState.currentProject?.git_repo_path, projectState.currentProject?.local_repo_path];
    const lower = path.toLowerCase();
    for (const rawRoot of roots) {
        const root = String(rawRoot || '').replace(/\\/g, '/').replace(/\/+$/, '');
        if (root && lower.startsWith(root.toLowerCase() + '/')) {
            path = path.slice(root.length + 1);
            break;
        }
    }
    return path.replace(/^\.\//, '').replace(/^\/+/, '');
}

function _absPathForOpenTab(tab, path) {
    const rel = String(path || '').replace(/\\/g, '/').replace(/^\/+/, '');
    if (tab && tab.workspaceRootId) {
        const root = (repoState.workspaceRoots || []).find(r => r.id === tab.workspaceRootId);
        const base = String((root && root.path) || '').replace(/\\/g, '/').replace(/\/+$/, '');
        if (base) return `${base}/${rel}`;
    }
    const base = String(projectState.currentProject?.local_repo_path || projectState.currentProject?.git_repo_path || '')
        .replace(/\\/g, '/').replace(/\/+$/, '');
    return base ? `${base}/${rel}` : rel;
}

/**
 * 软退出全屏：不走 toggleChatFullscreen 退出分支（避免 reload 项目页 / 打断对话）。
 * 用于从全屏聊天点击工单/文件链接时缩回右侧工作台。
 */

/** 从主舞台文档菜单：新建会话并把当前文档挂到 AI 聊天 */
async function citeDocumentToChat(tab) {
    if (!tab) return;
    let text = tab._content || '';
    if (!text && tab.type === 'knowledge' && tab.docId) {
        try {
            const data = await api(`/knowledge/index/${tab.docId}`);
            text = data.content || '';
            tab._content = text;
        } catch (e) {
            showToast(`读取文档失败: ${e.message}`, 'error');
            return;
        }
    }
    if (!text) {
        showToast('当前文档还没有内容可引用', 'warning');
        return;
    }

    const basename = String(
        tab.type === 'knowledge'
            ? (tab.filename || tab.title || 'document.md')
            : (tab.path || tab.title || 'file')
    ).replace(/\\/g, '/').split('/').pop();
    const filename = /\.\w+$/.test(basename) ? basename : `${basename}.md`;

    if (typeof adsShell !== 'undefined') {
        try { adsShell.openRight({ tab: 'chat' }); } catch {}
        try { adsShell.remountChatToWorkbench?.(); } catch {}
    } else if (typeof toggleChatPanel === 'function' && !chatState.chatPanelOpen) {
        toggleChatPanel();
    }

    try {
        await newChatSession();
    } catch (e) {
        console.warn('[cite-chat] 新建会话失败，沿用当前会话', e);
    }

    chatState.chatPendingDocs = [{ filename, text, chars: text.length }];
    if (typeof renderChatDocPreviews === 'function') renderChatDocPreviews();

    const input = document.getElementById('chatInput');
    if (input) {
        const hint = tab.type === 'knowledge' && tab.docId
            ? `请结合附件「${filename}」（知识库 ads-kb:${tab.docId}）`
            : `请结合附件「${filename}」`;
        input.value = hint + ' ';
        input.focus();
        if (typeof autoResizeChatInput === 'function') autoResizeChatInput();
    }
    showToast(`已新建会话并引用 ${filename}`, 'success');
}

function _exitChatFullscreenSoft() {
    if (!chatState.chatFullscreen && !document.body.classList.contains('chat-fullscreen')) return false;
    // 搬回右侧工作台会把 chatMessages 的 scrollTop 清零：先记住当前位置，挂回去后还原
    const chatScroll = _snapshotChatScroll();
    chatState.chatFullscreen = false;
    document.body.classList.remove('chat-fullscreen', 'chat-split');
    // 清掉可能残留的 inline，避免顶栏/指标条错位导致顶端留空
    try {
        document.querySelector('.top-bar')?.style.removeProperty('display');
        const mb = document.getElementById('metricsBar');
        if (mb) {
            mb.style.removeProperty('top');
            mb.style.removeProperty('z-index');
        }
    } catch {}
    const btn = document.getElementById('chatFullscreenBtn');
    if (btn) { btn.textContent = '⛶'; btn.title = '全屏'; }
    const splitBtn = document.getElementById('chatSplitBtn');
    if (splitBtn) splitBtn.style.display = 'none';
    try { _destroyAllSplitPanes(); } catch {}
    try { _updateFullscreenProjectLabel(); } catch {}
    try {
        if (typeof adsShell !== 'undefined' && adsShell.isProjectShell()) {
            adsShell.remountChatToWorkbench();
        }
    } catch {}
    _persistChatWorkspace();
    // 右侧工作台可能要等调用方随后 openRight 才可见，所以按帧多次还原（同退出全屏按钮的做法）
    _restoreChatScroll(chatScroll);
    return true;
}

/** 全局助手没有当前项目。全屏时在聊天右侧用标签页打开本地文件。 */

let _chatFileActive = '';

function _collectChatPathHints() {
    const parts = [];
    (typeof chatState.chatHistory !== 'undefined' ? chatState.chatHistory : []).forEach(m => {
        if (m && m.content) parts.push(String(m.content));
    });
    const box = document.getElementById('chatMessages');
    if (box) parts.push(box.textContent || '');
    const blob = parts.join('\n');
    const found = [];
    const seen = new Set();
    const re = /[A-Za-z]:[\\/][^\s"'<>|*?\r\n]+|\$[A-Za-z_][A-Za-z0-9_]*(?:[\\/][^\s"'<>|*?\r\n]+)?|%[A-Za-z_][A-Za-z0-9_]*%(?:[\\/][^\s"'<>|*?\r\n]+)?|(?:[\w.\-]+[\\/]){1,8}[\w.\-]+/g;
    let m;
    while ((m = re.exec(blob)) && found.length < 80) {
        const p = m[0].replace(/[.,;:)）】\]\}>`'"]+$/g, '');
        if (!p || seen.has(p)) continue;
        seen.add(p);
        found.push(p);
    }
    return found;
}

function _ensureChatFilePane() {
    let pane = document.getElementById('chatFilePane');
    if (pane) return pane;
    const body = document.getElementById('chatPanelBody');
    if (!body) return null;
    pane = document.createElement('div');
    pane.id = 'chatFilePane';
    pane.innerHTML = '<div class="chat-file-tabs" id="chatFileTabs"></div><div class="chat-file-view" id="chatFileView"></div>';
    const tasks = document.getElementById('tasksSidePanel');
    if (tasks && tasks.parentElement === body) body.insertBefore(pane, tasks);
    else body.appendChild(pane);
    return pane;
}

function _chatFileTabId(path) {
    return String(path || '').replace(/\\/g, '/').toLowerCase();
}

function _renderChatFileTabs() {
    const controls = createRenderActions();
    const bar = document.getElementById('chatFileTabs');
    if (!bar) return;
    controls.mount(bar, chatState.chatFileTabs.map((tab, i) => {
        const active = tab.id === _chatFileActive ? ' active' : '';
        const realPath = (tab.loaded && tab.loaded.path) || tab.path || '';
        return `<button type="button" class="chat-file-tab${active}" draggable="true" data-file-path="${escapeHtml(realPath)}" ${controls.click(() => _activateChatFileTab(i))} title="${escapeHtml(realPath)}">`
            + `<span>${escapeHtml(tab.title)}</span>`
            + `<span class="chat-file-tab-x" ${controls.click(event => { event.stopPropagation(); _closeChatFileTab(i); })}>×</span>`
            + `</button>`;
    }).join(''));
}

function _renderChatFileBody(tab) {
    const view = document.getElementById('chatFileView');
    if (!view || !tab) return;
    if (tab.error) {
        view.innerHTML = `<div class="chat-file-error">${escapeHtml(tab.error)}</div>`;
        return;
    }
    if (!tab.loaded) {
        view.innerHTML = `<div class="chat-file-error">正在打开…</div>`;
        return;
    }
    const data = tab.loaded;
    if (data.kind === 'image') {
        const src = '/api/local-file?path=' + encodeURIComponent(data.path);
        view.innerHTML = `<div class="main-ws-img"><img src="${src}" alt="${escapeHtml(data.filename || '')}"></div>`;
        return;
    }
    if (data.kind === 'binary') {
        view.innerHTML = `<div class="chat-file-error">${escapeHtml(data.message || '无法按文本打开')}</div>`;
        return;
    }
    const text = data.content || '';
    const name = data.filename || tab.title || '';
    const isMd = /\.(md|markdown)$/i.test(name);
    if (isMd && typeof _renderMdDocument === 'function') {
        view.innerHTML = `<div class="md-preview">${_renderMdDocument(text)}</div>`
            + (data.truncated ? '<div class="chat-file-error">文件较长，只显示前面一部分</div>' : '');
        if (typeof _highlightMdCode === 'function') _highlightMdCode(view);
        return;
    }
    const lines = text.split('\n');
    const start = tab.lineStart || 0;
    const end = tab.lineEnd || start;
    const html = lines.map((line, idx) => {
        const n = idx + 1;
        const mark = start && n >= start && n <= end ? ' chat-file-line-mark' : '';
        return `<div class="chat-file-line${mark}" id="chatFileLine${n}"><span class="chat-file-ln">${n}</span><span class="chat-file-code">${escapeHtml(line) || ' '}</span></div>`;
    }).join('');
    view.innerHTML = `<div class="chat-file-codeview">${html}</div>`
        + (data.truncated ? '<div class="chat-file-error">文件较长，只显示前面一部分</div>' : '');
    if (start) {
        const el = document.getElementById('chatFileLine' + start);
        if (el) el.scrollIntoView({ block: 'center' });
    }
}

function _activateChatFileTab(index) {
    const tab = chatState.chatFileTabs[index];
    if (!tab) return;
    _chatFileActive = tab.id;
    _renderChatFileTabs();
    _renderChatFileBody(tab);
}

function _closeChatFileTab(index) {
    const tab = chatState.chatFileTabs[index];
    if (!tab) return;
    chatState.chatFileTabs.splice(index, 1);
    if (!chatState.chatFileTabs.length) {
        _chatFileActive = '';
        document.getElementById('chatPanelBody')?.classList.remove('has-chat-files');
        const view = document.getElementById('chatFileView');
        if (view) view.innerHTML = '';
        _renderChatFileTabs();
        return;
    }
    if (tab.id === _chatFileActive) {
        const next = chatState.chatFileTabs[Math.min(index, chatState.chatFileTabs.length - 1)];
        _chatFileActive = next.id;
        _renderChatFileBody(next);
    }
    _renderChatFileTabs();
}

async function _openGlobalChatFile(filePath, lineStart, lineEnd) {
    const raw = String(filePath || '').trim();
    if (!raw) return;
    const fullscreen = (typeof chatState.chatFullscreen !== 'undefined' && chatState.chatFullscreen)
        || document.body.classList.contains('chat-fullscreen');
    if (!fullscreen && typeof toggleChatFullscreen === 'function') {
        toggleChatFullscreen();
    }
    const pane = _ensureChatFilePane();
    if (!pane) return;
    document.getElementById('chatPanelBody')?.classList.add('has-chat-files');
    const id = _chatFileTabId(raw);
    let tab = chatState.chatFileTabs.find(t => t.id === id);
    if (!tab) {
        const title = raw.replace(/\\/g, '/').split('/').pop() || raw;
        tab = { id, path: raw, title, lineStart: lineStart || 0, lineEnd: lineEnd || 0, loaded: null, error: '' };
        chatState.chatFileTabs.push(tab);
    } else {
        tab.lineStart = lineStart || tab.lineStart || 0;
        tab.lineEnd = lineEnd || tab.lineEnd || tab.lineStart || 0;
        tab.error = '';
    }
    _chatFileActive = tab.id;
    _renderChatFileTabs();
    _renderChatFileBody(tab);
    try {
        const data = await api('/chat/local-preview', {
            method: 'POST',
            body: { path: raw, hints: _collectChatPathHints() },
        });
        if (!chatState.chatFileTabs.includes(tab)) return;
        tab.loaded = data;
        tab.error = '';
        if (data.filename) tab.title = data.filename;
        if (_chatFileActive === id) {
            _renderChatFileTabs();
            _renderChatFileBody(tab);
        }
    } catch (e) {
        tab.error = (e && e.message) ? e.message : '打开失败';
        if (_chatFileActive === id) _renderChatFileBody(tab);
    }
}

/** URL → Tab 标题：主机名(含端口) + 路径尾段（截断），开 Tab 列表里好认 */
function _webTabTitle(url) {
    try {
        const u = new URL(url);
        const segs = (u.pathname || '').split('/').filter(Boolean);
        const last = segs.length ? decodeURIComponent(segs[segs.length - 1]).slice(0, 24) : '';
        return (u.host || u.hostname) + (last ? ' · ' + last : '');
    } catch (e) {
        return String(url || '').replace(/^https?:\/\//i, '').slice(0, 40);
    }
}

/** 聊天里的超链接 → 主舞台「网页 Tab」内嵌打开；不在项目壳层时退回系统浏览器 */
function openWebTabFromChat(url, customTitle) {
    url = String(url || '').replace(/<\/?[a-zA-Z][^>]*>$/g, '').trim();
    url = builtinPreviewHref(url) || url;
    if (!/^https?:\/\//i.test(url)) return;
    if (typeof adsShell !== 'undefined' && adsShell.isProjectShell && adsShell.isProjectShell() && projectState.currentProjectId) {
        try { _exitChatFullscreenSoft(); } catch {}
        try { adsShell.openRight({ tab: 'chat' }); } catch {}
        try { adsShell.remountChatToWorkbench(); } catch {}
        adsShell.openMain({ type: 'web', url, title: customTitle || _webTabTitle(url) });
        return;
    }
    window.open(url, '_blank');
}

/** 系统默认浏览器打开 URL：走后端 webbrowser.open，比 window.open 在应用壳里更可靠 */
async function _openUrlInSystemBrowser(url) {
    if (!/^https?:\/\//i.test(url || '')) return;
    try {
        await api(`/open-in-browser?url=${encodeURIComponent(url)}`, { cache: 'no-store' });
    } catch (e) {
        if (e.status >= 400 && e.status < 500) {
            showToast(e.message, 'error');
            return;
        }
        try { window.open(url, '_blank', 'noopener'); }
        catch { showToast('无法打开浏览器', 'error'); }
    }
}

/** 从聊天/日志跳转打开文件：退出全屏 → 主舞台工作区 Tab，否则回退仓库页 */
function openRepoFileFromChat(filePath, lineStart, lineEnd) {
    if (!projectState.currentProjectId) {
        _openGlobalChatFile(filePath, lineStart, lineEnd);
        return;
    }
    const raw = String(filePath || '').trim().replace(/\\/g, '/');
    if (!raw) return;

    const openFile = (target) => {
        _exitChatFullscreenSoft();
        const path = target.path;
        const go = () => {
            if (typeof adsShell !== 'undefined' && adsShell.isProjectShell()) {
                try { adsShell.openRight({ tab: 'chat' }); } catch {}
                try { adsShell.remountChatToWorkbench(); } catch {}
                // 带行号范围：文件打开后自动滚动并高亮该范围（代码引用卡/报错链接跳转用）
                adsShell.openMain({
                    type: 'file',
                    path,
                    workspaceRootId: target.workspaceRootId || '',
                    lineStart: lineStart || 0,
                    lineEnd: lineEnd || 0,
                });
                return;
            }
            switchTab('repo');
            if (target.workspaceRootId) {
                repoState.repoVcsTab = 'root:' + target.workspaceRootId;
                _saveRepoPref();
                setTimeout(() => viewRepoFile(path, null), 450);
                return;
            }
            // 聊天/日志里的路径都是**主仓库**的相对路径（后端 artifacts 记的就是它），
            // 而仓库页会恢复上次选的仓库 —— 不强制切回主仓库，会拿 UE5 的根去解
            // ThunderStrike 的相对路径，报个莫名其妙的 404
            repoState.repoForcePrimaryOnce = true;
            setTimeout(() => viewRepoFile(path, null), 450);
        };
        // 全屏可能发生在尚未进入项目壳层时：先进入项目再打开
        if (typeof adsShell !== 'undefined' && !adsShell.isProjectShell()) {
            try { showProjectDetail(projectState.currentProjectId); } catch {}
            setTimeout(go, 280);
            return;
        }
        go();
    };

    _resolveChatFileTarget(raw).then(target => {
        if (!target) {
            // 放宽：工作区根之外的绝对路径（如 AI 记忆文件 ~/.codebuddy/...）回退到聊天文件面板
            _openGlobalChatFile(raw, lineStart, lineEnd);
            return;
        }
        openFile(target);
    }).catch(() => {
        const path = _normalizeChatFilePath(raw);
        if (path && !/^[A-Za-z]:\//.test(path)) openFile({ path, workspaceRootId: '' });
        else _openGlobalChatFile(raw, lineStart, lineEnd);
    });
}

/**
 * 将报错文本中的"文件路径:行号"模式转为可点击链接。
 * 支持：MSVC / GCC / Clang / Python / Node.js 等常见格式。
 */
function _linkifyErrors(controls, text) {
    if (!text || !projectState.currentProjectId) return escHtml(text);

    // 先转义 HTML
    let escaped = escHtml(text);

    // 匹配模式（替换顺序：长模式优先）
    // 1. MSVC: path\to\file.cpp(123): 或 path/to/file.cpp(123):
    escaped = escaped.replace(
        /([\w/\\.\-]+\.(?:cpp|h|cs|py|ts|js|go|rs|java|swift|kt|lua|ue|uasset|ini|cfg))\((\d+)\)/gi,
        (_, fp, ln) => `<a class="err-file-link" href="#" draggable="true" data-file-path="${fp.replace(/\\/g, '/')}" ${controls.click(event => { event.preventDefault(); openRepoFileFromChat(fp.replace(/\\/g, '/')); })} title="打开 ${fp} 第 ${ln} 行">${fp}(${ln})</a>`
    );

    // 2. GCC/Python/Node: path/to/file.ext:行号  或  path/to/file.ext:行号:列号
    escaped = escaped.replace(
        /([\w/\\.\-]+\.(?:cpp|h|cs|py|ts|js|go|rs|java|swift|kt|lua|ini|cfg)):(\d+)(?::\d+)?/gi,
        (match, fp, ln) => {
            return `<a class="err-file-link" href="#" draggable="true" data-file-path="${fp.replace(/\\/g, '/')}" ${controls.click(event => { event.preventDefault(); openRepoFileFromChat(fp.replace(/\\/g, '/')); })} title="打开 ${fp} 第 ${ln} 行">${match}</a>`;
        }
    );

    // 3. Python: File "path/to/file.py", line 123
    escaped = escaped.replace(
        /File &quot;([\w/\\.\-]+\.py)&quot;, line (\d+)/gi,
        (_, fp, ln) => `File <a class="err-file-link" href="#" draggable="true" data-file-path="${fp.replace(/\\/g, '/')}" ${controls.click(event => { event.preventDefault(); openRepoFileFromChat(fp.replace(/\\/g, '/')); })} title="打开 ${fp} 第 ${ln} 行">&quot;${fp}&quot;</a>, line ${ln}`
    );

    return escaped;
}

/** 从 git read_file 的消息文本中尝试提取文件路径 */
function extractPathFromGitMsg(msg) {
    // 匹配常见格式：路径/文件名.ext 或 `path/to/file.ext`
    const m = msg.match(/`([\w\-./]+\.\w+)`/) || msg.match(/([\w\-./]+\.\w+)/);
    return m ? m[1] : '';
}

/**
 * 显示欢迎消息
 */
function _projectTraitsList(p) {
    if (!p) return [];
    const t = p.traits;
    if (Array.isArray(t)) return t;
    try { return JSON.parse(t || '[]'); } catch { return []; }
}

function showChatWelcome() {
    const controls = createRenderActions();
    const container = document.getElementById('chatMessages');
    // 欢迎页也是"这个 context 的内容"，否则下次检查又会判定成脏数据反复重载
    _markChatRendered();
    if (projectState.currentProjectId) {
        const name = projectState.currentProject?.name || '本项目';
        const desc = (projectState.currentProject?.description || '').trim();
        const traits = _projectTraitsList(projectState.currentProject);
        const traitLine = traits.length ? traits.slice(0, 6).join(' · ') : '';
        const ask = encodeURIComponent(
            `请根据项目「${name}」${desc ? '（' + desc + '）' : ''}的背景，分析 3-4 个可行开发方向（含取舍），让我选一个后再创建第一条需求。`
        );
        controls.mount(container, `
            <div class="chat-welcome">
                <div class="chat-welcome-icon">🤖</div>
                <div class="chat-welcome-title">AI 开发助手 · ${escapeHtml(name)}</div>
                <div class="chat-welcome-desc">
                    项目已就绪。我会根据名称、描述和特征给出方向，由你决策后再开工。<br>
                    ${desc ? `<small>${escapeHtml(desc)}</small>` : ''}
                    ${traitLine ? `<small>${escapeHtml(traitLine)}</small>` : ''}
                </div>
                <div class="icebreak-options" style="margin-top:16px;text-align:left;max-width:420px;margin-left:auto;margin-right:auto;">
                    <button type="button" class="icebreak-option" ${controls.click(() => pickIcebreakOption(ask))}>
                        <span class="icebreak-idx">1</span>
                        <span class="icebreak-label">根据项目背景分析开发方向</span>
                        <span class="icebreak-hint">推荐</span>
                    </button>
                    <button type="button" class="icebreak-option" ${controls.click(() => { pickIcebreakOption(encodeURIComponent('先做最小可用原型，验证主流程。')); })}>
                        <span class="icebreak-idx">2</span>
                        <span class="icebreak-label">先做最小可用原型</span>
                    </button>
                    <button type="button" class="icebreak-option" ${controls.click(() => document.getElementById('chatInput')?.focus())}>
                        <span class="icebreak-idx">3</span>
                        <span class="icebreak-label">我自己说第一个想法</span>
                    </button>
                </div>
            </div>
        `);
    } else {
        container.innerHTML = `
            <div class="chat-welcome">
                <div class="chat-welcome-icon">🤖</div>
                <div class="chat-welcome-title">AI 开发助手</div>
                <div class="chat-welcome-desc">
                    我可以帮你创建新项目、了解系统功能<br>
                    <small>💡 试试说：</small><br>
                    <small>"帮我创建一个新项目"</small><br>
                    <small>"这个系统能做什么？"</small>
                </div>
            </div>
        `;
    }
}

/**
 * 显示 Job 选择提示
 */
function showJobHint() {
    // 移除可能存在的 job header
    document.querySelector('.chat-job-header')?.remove();

    const container = document.getElementById('chatMessages');
    container.innerHTML = `
        <div class="chat-job-hint">
            <div class="hint-icon">🔧</div>
            <div class="hint-text">
                在看板中点击工单卡片<br>
                或在 Pipeline 中点击 Job 节点<br>
                即可查看该工单的 AI 对话记录
            </div>
        </div>
    `;
}

/**
 * 选中工单并加载对话 — 可从看板卡片点击触发
 */
function selectTicketForChat(ticketId, ticketTitle) {
    if (typeof ticketState.ticketFullscreen !== 'undefined' && ticketState.ticketFullscreen) {
        toggleTicketFullscreen();
    }
    chatState.chatCurrentTicketId = ticketId;
    chatState.chatCurrentTicketTitle = ticketTitle || '';

    // 模式必须在 openRight 之前定下来：openRight 会按当前模式补载内容，
    // 还停在 global 的话它会拉一遍全局历史，而那个请求可能**晚于**
    // 下面的 loadTicketConversations 返回，把工单对话冲掉。
    chatState.chatMode = 'job';

    // 打开右侧对话（壳层）或旧聊天面板。
    // suppress：这里马上要 loadTicketConversations(ticketId)（单个工单），
    // 让 openRight 再拉一遍 loadAllTicketConversations（整个 Feed）纯属打架。
    _withChatReloadSuppressed(() => {
        if (typeof adsShell !== 'undefined' && adsShell.isProjectShell()) {
            adsShell.openRight({ tab: 'chat', ticketId });
        } else if (!chatState.chatPanelOpen) {
            toggleChatPanel();
        }
    });

    // 切换到 job 模式（更新 tab 样式、隐藏输入框）
    document.getElementById('chatModeGlobal')?.classList.toggle('active', false);
    document.getElementById('chatModeJob')?.classList.toggle('active', true);
    document.getElementById('chatModeGroup')?.classList.toggle('active', false);
    document.getElementById('chatPanelTitle').textContent = '工单对话';
    document.getElementById('chatPanelIcon').textContent = '🔧';
    document.getElementById('chatPanelInput').style.display = 'none';
    document.getElementById('chatMessages').style.display = '';
    document.getElementById('groupChatMessages').style.display = 'none';

    // 直接加载该工单对话（标题固定在顶部）
    loadTicketConversations(ticketId);
}

/**
 * 从聊天卡片「查看工单 →」跳转：若处于全屏聊天则先退出全屏（缩回右侧），
 * 再切到该工单的工单对话窗口并选中。
 * 不走 toggleChatFullscreen 的退出分支（那会 reload 项目页 + loadChatHistory 回到 global），
 * 这里手动缩回全屏样式后直接进 job 模式。
 */
function openTicketInChat(ticketId, ticketTitle) {
    if (!ticketId) return;
    // 退出全屏 / 分屏，缩回右侧停靠（不 reload）
    _exitChatFullscreenSoft();
    // 切到该工单对话（内部会确保面板打开 + job 模式 + 加载会话）
    selectTicketForChat(ticketId, ticketTitle);
}

/**
 * 清除 Job 选择
 */
function clearJobSelection() {
    chatState.chatCurrentTicketId = null;
    chatState.chatCurrentTicketTitle = '';
    document.querySelectorAll('.chat-job-header').forEach(el => el.remove());
    document.querySelectorAll('.ticket-section-highlight').forEach(el => el.classList.remove('ticket-section-highlight'));
}

/**
 * 清空聊天面板
 */
function clearChatPanel() {
    if (chatState.chatMode === 'global') {
        // v0.20：清空 = 新建会话（保留历史可查）
        newChatSession();
    } else {
        clearJobSelection();
    }
}

// 聊天输入历史（类 terminal 上下键回溯）
// 从 localStorage 恢复历史（刷新后保留）
const _chatInputHistory = (() => {
    try { return JSON.parse(localStorage.getItem('chatInputHistory') || '[]'); } catch { return []; }
})();



// 与 _chatInputHistory 逐条对齐的附件快照（{ images, docs } 或 null）。
// 图片是 base64，单条会比较大：用单独的 key 存 localStorage，配额不够时退化成只留非 base64 的引用。
const _CHAT_INPUT_ATTACHMENTS_KEY = 'chatInputAttachments';

function _loadChatInputAttachments() {
    try {
        const raw = JSON.parse(localStorage.getItem(_CHAT_INPUT_ATTACHMENTS_KEY) || '[]');
        if (Array.isArray(raw)) {
            // 与历史逐条对齐（历史可能比上次存的附件新/旧），再按最新历史补位
            while (raw.length < _chatInputHistory.length) raw.push(null);
            raw.length = _chatInputHistory.length;
            return raw;
        }
    } catch { /* 解析失败或超限时退回空快照 */ }
    return _chatInputHistory.map(() => null);
}

let _chatInputAttachments = _loadChatInputAttachments();

function _persistChatInputAttachments() {
    // 先原样存；localStorage 空间不够（base64 图片太多/太大）时，退化成只留非 base64 图片与文档元信息
    for (const stripBase64 of [false, true]) {
        const data = stripBase64
            ? _chatInputAttachments.map(att => att ? {
                ...att,
                images: (att.images || []).filter(src => !String(src).startsWith('data:')),
                docs: (att.docs || []).map(doc => ({ ...doc, text: undefined })),
            } : null)
            : _chatInputAttachments;
        try {
            localStorage.setItem(_CHAT_INPUT_ATTACHMENTS_KEY, JSON.stringify(data));
            return;
        } catch { /* 继续降级或放弃 */ }
    }
}

// 只给最近 N 条历史保留附件，避免 base64 越攒越占内存
const _CHAT_INPUT_ATTACHMENT_KEEP = 20;

/** 让附件槽位数与历史条数一致（刷新后历史从 localStorage 回来但没有附件，补 null） */
function _syncChatAttachmentSlots() {
    while (_chatInputAttachments.length < _chatInputHistory.length) _chatInputAttachments.push(null);
    while (_chatInputAttachments.length > _chatInputHistory.length) _chatInputAttachments.pop();
}

/** 当前待发送的图片 / 文档快照；没有附件时为 null */
function _snapshotChatAttachments() {
    const images = [...chatState.chatPendingImages];
    const docs = chatState.chatPendingDocs.map(doc => ({ ...doc }));
    return (images.length || docs.length) ? { images, docs } : null;
}

/** 上键 / 下键回溯到第 index 条（-1 = 按上键之前的草稿）时，把那条的附件也放回待发送区 */
function _restoreChatInputAttachments(index) {
    const att = index >= 0 ? _chatInputAttachments[index] : chatState.chatInputDraftAttachments;
    chatState.chatPendingImages = [...(att?.images || [])];
    chatState.chatPendingDocs = (att?.docs || []).map(doc => ({ ...doc }));
    renderChatImagePreviews();
    renderChatDocPreviews();
}

/** 把一次输入（普通消息 / 斜杠命令）压进上下键回溯历史 ——
 *  原来只有 sendChatMessage 里存，斜杠命令走单独分支就被漏掉，上翻找不到。
 *  连续重复的输入跟最近一条相同时不再推一次，避免历史里一长串重复项。
 *  attachments 是这条输入附带的图片 / 文档（见 _snapshotChatAttachments），回溯时一起捞回。*/
function _rememberChatInput(message, attachments) {
    if (message && message !== _chatInputHistory[0]) {
        _syncChatAttachmentSlots();
        _chatInputHistory.unshift(message);
        _chatInputAttachments.unshift(attachments || null);
        if (_chatInputHistory.length > 50) { _chatInputHistory.pop(); _chatInputAttachments.pop(); }
        _chatInputAttachments.forEach((att, i) => {
            if (att && i >= _CHAT_INPUT_ATTACHMENT_KEEP) _chatInputAttachments[i] = null;
        });
        try { localStorage.setItem('chatInputHistory', JSON.stringify(_chatInputHistory)); } catch {}
    } else if (message) {
        // 与最近一条相同：历史不重复推，附件以这一次为准
        _syncChatAttachmentSlots();
        _chatInputAttachments[0] = attachments || null;
    }
    _persistChatInputAttachments();
    chatState.chatHistoryIdx = -1;
    chatState.chatInputDraft = '';
    chatState.chatInputDraftAttachments = null;
}

/**
 * 处理键盘事件
 */

export {
    _absPathForOpenTab,
    _chatFileTabId,
    _chatInputHistory,
    _restoreChatInputAttachments,
    _snapshotChatAttachments,
    _collectChatPathHints,
    _exitChatFullscreenSoft,
    _isClickableFilePath,
    _linkifyErrors,
    _normalizeChatFilePath,
    _openUrlInSystemBrowser,
    _previewAttachedDocText,
    _projectTraitsList,
    _rememberChatInput,
    _stripPathNoise,
    _webTabTitle,
    citeDocumentToChat,
    clearJobSelection,
    copyChatBubble,
    doConfirmSaveDoc,
    extractPathFromGitMsg,
    formatAssistantChatContent,
    formatChatContent,
    generatedToolImages,
    initChatBubbleContextMenu,
    openChatImageViewer,
    openKnowledgeDocFromChat,
    openKnowledgeDocViewer,
    openRepoFileFromChat,
    openTicketInChat,
    openWebTabFromChat,
    saveChatBubbleToFile,
    saveChatBubbleToRepo,
    selectTicketForChat,
    showChatWelcome,
};
