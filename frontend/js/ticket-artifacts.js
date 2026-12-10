import { openChatFromLog, openTaskFromLog } from './activity-log.js';
import { getStatusLabel, showToast } from './agents.js';
import { api, requestRaw } from './api.js';
import { appendChatBubble, sendChatMessage } from './chat-compose.js';
import {
    _exitChatFullscreenSoft, _linkifyErrors, _webTabTitle, openRepoFileFromChat,
    openTicketInChat, openWebTabFromChat, selectTicketForChat,
} from './chat-files.js';
import { _nextCardId, toggleChatFullscreen, toggleChatPanel } from './chat-panel.js';
import { loadChatHistory, switchChatSession } from './chat-sessions.js';
import {
    _applyTicketLiveStreamToTasks, _openTasksPanel, _openTicketTasksPanel,
    _syncRunningCliTasksForProject,
} from './chat-thinking.js';
import { autoResizeChatInput, getStatusColor, scrollChatToBottom } from './commands.js';
import { loadDeliveryPage } from './delivery.js';
import { createRenderActions } from './dom/list-controls.js';
import { flyToAiTasksMetric } from './dom/fly-to-metric.js';
import { escHtml, escapeHtml } from './dom/text.js';
import { showProjectDetail, switchTab } from './navigation.js';
import { refreshBoard } from './projects.js';
import { loadRequirements } from './requirements.js';
import { adsShell } from './shell.js';
import { chatState, projectState, ticketState } from './state.js';
import { openTicketDrawer } from './ticket-drawer.js';
import { refreshTimeline } from './timeline.js';

// ==================== UE 框架方案卡片（v0.18 A.6） ====================

// localStorage key：per-project 最后一次成功生成的摘要，刷新后识别"已执行过"防重复点
function _ueFwDoneKey(projectId) { return `uefw_done:${projectId}`; }

function _ueFwReadDone(projectId) {
    try {
        const raw = localStorage.getItem(_ueFwDoneKey(projectId));
        return raw ? JSON.parse(raw) : null;
    } catch { return null; }
}

function _ueFwWriteDone(projectId, info) {
    try {
        localStorage.setItem(_ueFwDoneKey(projectId), JSON.stringify(info));
    } catch {}
}

function _ueFwRelTime(iso) {
    if (!iso) return '';
    const diff = Date.now() - new Date(iso).getTime();
    if (diff < 60000) return '刚刚';
    if (diff < 3600000) return Math.floor(diff / 60000) + ' 分钟前';
    if (diff < 86400000) return Math.floor(diff / 3600000) + ' 小时前';
    return Math.floor(diff / 86400000) + ' 天前';
}

/**
 * v0.19.1 action state 持久化：通过 PATCH 把卡片按钮点击结果回写到 chat_messages
 *
 * @param {string} messageId  chat_messages.id
 * @param {'executed'|'cancelled'} state
 * @param {object?} result  可选摘要，如 {commit, template, project_name, at}
 */
async function patchActionState(messageId, state, result = null) {
    if (!messageId || !projectState.currentProjectId) return false;
    try {
        await api(`/projects/${projectState.currentProjectId}/chat/messages/${messageId}/action-state`, {
            method: 'PATCH',
            body: { state, result: result || undefined },
        });
        return true;
    } catch (e) {
        console.warn('[action-state] patch failed:', e);
        return false;
    }
}

/**
 * 通用"已执行 / 已取消"占位卡片渲染
 * 历史消息刷新回来时，state ∈ executed / cancelled 直接走此分支，避免重复可点按钮
 */
function renderActionStateSummary(controls, action) {
    const state = action._state;
    const result = action._result || {};
    const isExec = state === 'executed';
    const title = isExec ? '✅ 已执行' : '✗ 已取消';
    const borderColor = isExec ? 'var(--success)' : 'var(--text-muted)';
    const opacity = isExec ? '1' : '0.6';

    // 根据卡片类型给一个简短的执行摘要
    let summary = '';
    if (action.type === 'propose_ue_framework' && isExec) {
        const tmpl = escapeHtml(result.template || action.recommended_template || '?');
        const pname = escapeHtml(result.project_name || action.project_name_target || '?');
        const commit = escapeHtml((result.commit || '').slice(0, 10) || '?');
        const atStr = result.at ? `（${escapeHtml(_ueFwRelTime(result.at))}）` : '';
        summary = `模板 <code>${tmpl}</code> → <code>${pname}</code> · commit <code>${commit}</code>${atStr}`;
    } else if (action.type === 'confirm_project' && isExec) {
        const pid = result.project_id || action._result?.project_id || '';
        const pname = escapeHtml(result.name || action.name || '?');
        const atStr = result.at ? ` · ${escapeHtml(result.at.slice(0,16).replace('T',' '))}` : '';
        summary = `项目 <strong>${pname}</strong> 已创建${atStr}`
            + (pid ? ` &nbsp;<span class="action-link" style="font-size:12px;" ${controls.click(() => showProjectDetail(pid))}>进入项目 →</span>` : '');
    } else if (action.type === 'confirm_requirement' && isExec) {
        summary = `需求 <strong>${escapeHtml(action.title || '?')}</strong> 已创建`;
    } else if (action.type === 'confirm_direct_ticket' && isExec) {
        const _tid = action._result?.ticket_id || action.ticket_id || '';
        summary = `工单 <strong>${escapeHtml(action.title || '?')}</strong> 已创建`
            + (_tid
                ? ` <div class="confirm-req-btns" style="margin-top:8px;"><button class="btn btn-sm btn-primary" ${controls.click(() => openTicketInChat(_tid))}>👁 查看工单</button></div>`
                : ` &nbsp;<span class="action-link" ${controls.click(() => switchTab('board'))}>查看看板 →</span>`);
    } else if (action.type === 'confirm_bug' && isExec) {
        summary = `Bug <strong>${escapeHtml(action.title || '?')}</strong> 已上报`;
    } else if (action.type === 'generate_image' && isExec) {
        const tag = action._result?.tag || '';
        const promptPreview = escapeHtml((action.prompt || '').slice(0, 40));
        summary = `生图已入队：${promptPreview}${(action.prompt || '').length > 40 ? '…' : ''}` +
                  (tag ? ` <code style="font-size:11px;">${escapeHtml(tag)}</code>` : '');    } else if (action.type === 'generate_video' && isExec) {
        summary = `生视频已入队：${escapeHtml((action.prompt || '').slice(0, 40))}`;
    } else if (!isExec && result.reason) {
        summary = `取消原因：${escapeHtml(result.reason)}`;
    }

    return `
    <div class="chat-action-card chat-action-state-summary"
         style="border-left-color: ${borderColor}; opacity: ${opacity};">
        <div class="action-title">${title}</div>
        ${summary ? `<div class="action-detail">${summary}</div>` : ''}
    </div>`;
}

/**
 * v0.19.1 对话一键流 —— 建项目成功后自动触发下一步
 *
 * 后端 CreateProjectAction 对 UE 项目已调 ProposeUEFrameworkAction 并把结果
 * 作为 assistant 消息持久化到 chat_messages。前端这里只要保证聊天面板是开的 +
 * 强制 reload 一次历史，propose 方案卡会自然渲染出来（复用 renderUEFrameworkCard）。
 *
 * auto_next 识别 propose_ue_framework / propose_icebreak。
 */
function runAutoNextAfterProjectCreated(projectId, autoNext) {
    if (!projectId || !autoNext || !autoNext.type) return;

    if (autoNext.type !== 'propose_ue_framework' && autoNext.type !== 'propose_icebreak') {
        console.warn('[auto_next] unsupported type:', autoNext.type);
        return;
    }

    // 确认跳转已生效
    if (typeof projectState.currentProjectId === 'undefined' || projectState.currentProjectId !== projectId) {
        // 晚一点再试一次（showProjectDetail 可能还没跑完）
        setTimeout(() => runAutoNextAfterProjectCreated(projectId, autoNext), 400);
        return;
    }

    // 打开聊天面板并拉出刚写入的破冰 / UE 方案卡
    const ensureChatOpen = () => {
        if (typeof chatState.chatPanelOpen !== 'undefined' && !chatState.chatPanelOpen
            && typeof toggleChatPanel === 'function') {
            toggleChatPanel();
        }
        if (autoNext.session_id && typeof switchChatSession === 'function') {
            switchChatSession(autoNext.session_id);
            return;
        }
        if (typeof loadChatHistory === 'function') {
            loadChatHistory();
        }
    };

    // 稍等片刻让 showProjectDetail 把 UI 切换完
    setTimeout(ensureChatOpen, 600);

    if (typeof showToast === 'function') {
        if (autoNext.type === 'propose_ue_framework') {
            showToast('检测到 UE 项目，已自动生成框架方案卡片', 'info');
        } else {
            showToast('已根据项目背景给出开发方向，请选择', 'info');
        }
    }
}

/**
 * 生图参数确认卡片
 */
const GEN_IMAGE_ENGINE_LABELS = { '': '系统默认', gemini: 'Gemini（推荐）', gemini2: 'Gemini 2', jimeng: '即梦', midjourney: 'Midjourney' };

function renderGenerateImageCard(controls, action) {
    if (action._message_id && action._state && action._state !== 'pending') {
        return renderActionStateSummary(controls, action);
    }
    const safeId = _nextCardId('genimg');
    const engines = ['', 'gemini', 'gemini2', 'jimeng', 'midjourney'];
    const engineLabels = GEN_IMAGE_ENGINE_LABELS;
    const engineOptions = engines.map(e =>
        `<option value="${e}" ${(action.engine || '') === e ? 'selected' : ''}>${engineLabels[e] || e}</option>`
    ).join('');
    const ratios = ['1:1', '16:9', '9:16', '4:3', '3:4'];
    const ratioOptions = ratios.map(r =>
        `<option value="${r}" ${(action.aspect_ratio || '1:1') === r ? 'selected' : ''}>${r}</option>`
    ).join('');
    const sizes = ['2K', '4K', '1K'];
    const sizeOptions = sizes.map(s =>
        `<option value="${s}" ${(action.image_size || '2K') === s ? 'selected' : ''}>${s}</option>`
    ).join('');
    return `
    <div class="chat-action-card chat-confirm-card" id="${safeId}"
         data-message-id="${escapeHtml(action._message_id || '')}"
         style="border-left-color: var(--accent);">
        <div class="action-title">🖼️ 生图参数确认</div>
        <div class="action-detail">
            <div class="confirm-req-meta" style="margin-bottom:6px;">Prompt</div>
            <textarea id="${safeId}_prompt" class="chat-genimg-prompt"
                style="width:100%;min-height:64px;background:var(--bg);color:var(--text);border:1px solid var(--border);border-radius:6px;padding:6px 8px;font-size:12px;resize:vertical;"
                >${escapeHtml(action.prompt || '')}</textarea>
            <div style="display:flex;gap:10px;margin-top:8px;flex-wrap:wrap;">
                <label style="font-size:12px;color:var(--text-muted);display:flex;flex-direction:column;gap:3px;">
                    引擎<select id="${safeId}_engine" style="background:var(--bg);color:var(--text);border:1px solid var(--border);border-radius:4px;padding:3px 6px;font-size:12px;">${engineOptions}</select>
                </label>
                <label style="font-size:12px;color:var(--text-muted);display:flex;flex-direction:column;gap:3px;">
                    比例<select id="${safeId}_ratio" style="background:var(--bg);color:var(--text);border:1px solid var(--border);border-radius:4px;padding:3px 6px;font-size:12px;">${ratioOptions}</select>
                </label>
                <label style="font-size:12px;color:var(--text-muted);display:flex;flex-direction:column;gap:3px;">
                    尺寸<select id="${safeId}_size" style="background:var(--bg);color:var(--text);border:1px solid var(--border);border-radius:4px;padding:3px 6px;font-size:12px;">${sizeOptions}</select>
                </label>
            </div>
        </div>
        <div class="confirm-req-btns" style="margin-top:10px;">
            <button class="btn btn-sm btn-primary" ${controls.click(() => doConfirmGenerateImage(safeId))}>🖼️ 确认生图</button>
            <button class="btn btn-sm" ${controls.click((_event, node) => { node.closest('.chat-action-card').style.opacity='0.5'; node.closest('.chat-action-card').querySelectorAll('button').forEach(b=>b.disabled=true); })}>✗ 取消</button>
        </div>
    </div>`;
}

async function doConfirmGenerateImage(cardId) {
    const controls = createRenderActions();
    const card = document.getElementById(cardId);
    if (!card || !projectState.currentProjectId) return;
    const prompt = document.getElementById(`${cardId}_prompt`)?.value.trim() || '';
    if (!prompt) { showToast('prompt 不能为空', 'error'); return; }
    const engine = document.getElementById(`${cardId}_engine`)?.value || '';
    const ratio  = document.getElementById(`${cardId}_ratio`)?.value  || '1:1';
    const size   = document.getElementById(`${cardId}_size`)?.value   || '2K';
    const msgId  = card.dataset.messageId || '';

    card.querySelectorAll('button').forEach(b => b.disabled = true);
    const btns = card.querySelector('.confirm-req-btns');
    if (btns) btns.innerHTML = '<span style="color:var(--text-muted);font-size:12px;">⏳ 提交中...</span>';

    try {
        const res = await api(`/projects/${projectState.currentProjectId}/chat/confirm-generate-image`, {
            method: 'POST',
            body: { prompt, engine, aspect_ratio: ratio, image_size: size,
                    message_id: msgId || undefined,
                    session_id: projectState.currentChatSessionId || undefined },
        });
        showToast('生图已入队 ' + (res.tag || ''), 'success');
        const cardRect = card.getBoundingClientRect();
        const label = [GEN_IMAGE_ENGINE_LABELS[engine] || engine || '系统默认', ratio, size].filter(Boolean).join(' · ');
        controls.replace(card, genImagePendingHtml(res.tag, label));
        flyToAiTasksMetric(cardRect, '🖼️');
        scrollChatToBottom();
        if (msgId) patchActionState(msgId, 'executed', { tag: res.tag });
    } catch (e) {
        showToast(`提交失败: ${e.message}`, 'error');
        if (btns) controls.mount(btns, `<button class="btn btn-sm btn-primary" ${controls.click(() => doConfirmGenerateImage(cardId))}>🖼️ 确认生图</button>
            <button class="btn btn-sm" ${controls.click((_event, node) => { node.closest('.chat-action-card').style.opacity='0.5'; node.closest('.chat-action-card').querySelectorAll('button').forEach(b=>b.disabled=true); })}>✗ 取消</button>`);
    }
}

// ==================== 即时生视频：参数确认卡 → 生成中占位 → 视频回显 ====================
// 后端 chat_video.py：点「生成」才入队；后台排队生成；完成后经 SSE video_generated 推回来。
// 刷新 / 切回会话时历史消息带 action_state=executed + tag，先出占位再查一次状态。

const GEN_VIDEO_PROVIDERS = { lightai: 'LightAI（排队短）', minimax_h3: '鼠鼠 MiniMax H3（排队较久）' };
const GEN_VIDEO_ASPECTS = ['16:9', '9:16', '1:1', '4:3', '3:4', '21:9'];
const GEN_VIDEO_RESOLUTIONS = ['480p', '720p', '1080p'];
const GEN_VIDEO_DURATIONS = [4, 5, 6, 8, 10, 15];

function _genVideoIdFromTag(tag) {
    const m = /^\[VIDEO_PENDING:(.+)\]$/.exec(String(tag || '').trim());
    return m ? m[1] : '';
}

function _genVideoLabel(a) {
    return `${a.duration}s · ${a.aspect_ratio} · ${a.resolution} · ${GEN_VIDEO_PROVIDERS[a.provider] || a.provider || ''}`;
}

function _genVideoUrl(requestId) {
    return `/generated-videos/${encodeURIComponent(requestId)}.mp4`;
}

/** 项目聊天走项目路由，全局聊天走 /chat */
function _genVideoApiBase() {
    return projectState.currentProjectId
        ? `/projects/${encodeURIComponent(projectState.currentProjectId)}/chat` : '/chat';
}

function _genVideoSelect(id, label, options, current) {
    const opts = options.map(o =>
        `<option value="${escapeHtml(o)}" ${String(o) === String(current) ? 'selected' : ''}>${escapeHtml(o)}</option>`).join('');
    return `<label style="font-size:12px;color:var(--text-muted);display:flex;flex-direction:column;gap:3px;">${label}` +
        `<select id="${id}" style="background:var(--bg);color:var(--text);border:1px solid var(--border);border-radius:4px;padding:3px 6px;font-size:12px;">${opts}</select></label>`;
}

function genVideoPendingHtml(requestId, note) {
    return _genPendingHtml('🎬', '视频生成中', `排队生成，完成后回到这里${note ? ` · ${escapeHtml(note)}` : ''}`, `data-gen-video="${escapeHtml(requestId)}"`);
}

function genImagePendingHtml(tag, note) {
    return _genPendingHtml('🖼️', '图片生成中', `${note ? escapeHtml(note) + ' · ' : ''}<a class="action-link" ${createRenderActions().click(() => switchTab('images'))}>查看图片队列 →</a>`, `data-gen-img="${escapeHtml(tag || '')}"`);
}

/** 生成中的占位卡：转圈 + 标题 + 每秒计时 + 一行说明（生图 / 生视频共用） */
function _genPendingHtml(icon, title, noteHtml, dataAttr) {
    _ensureGenTimer();
    return `<div class="chat-gen-pending" ${dataAttr}
        style="display:flex;align-items:center;gap:8px;padding:6px 10px;background:var(--bg-secondary);border-radius:8px;margin:4px 0;border:1px solid var(--border);">
        <div style="width:14px;height:14px;border:2px solid var(--primary);border-top-color:transparent;border-radius:50%;animation:spin 0.8s linear infinite;flex-shrink:0;"></div>
        <div style="flex:1;min-width:0;font-size:12px;color:var(--text);line-height:1.4;">
            <span>${icon} ${title}</span>
            <span class="gen-elapsed" data-started-at="${Date.now()}" style="color:var(--text-muted);font-variant-numeric:tabular-nums;">0:00</span>
            <div style="font-size:11px;color:var(--text-muted);">${noteHtml}</div>
        </div>
    </div>`;
}

let _genTimer = null;

function _tickGenElapsed() {
    const nodes = document.querySelectorAll('.gen-elapsed');
    if (!nodes.length) {
        clearInterval(_genTimer);
        _genTimer = null;
        return;
    }
    for (const el of nodes) {
        const start = parseInt(el.dataset.startedAt, 10) || Date.now();
        const total = Math.max(0, Math.floor((Date.now() - start) / 1000));
        const h = Math.floor(total / 3600), m = Math.floor(total % 3600 / 60), s = total % 60;
        el.textContent = h > 0
            ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
            : `${m}:${String(s).padStart(2, '0')}`;
    }
}

function _ensureGenTimer() {
    if (!_genTimer) _genTimer = setInterval(_tickGenElapsed, 1000);
}

function genVideoDoneHtml(data) {
    const url = data.result_url || _genVideoUrl(data.request_id);
    return `<div class="chat-gen-video" data-gen-video="${escapeHtml(data.request_id)}" style="margin:6px 0;">
        <video controls preload="metadata" src="${escapeHtml(url)}"
               style="max-width:100%;max-height:420px;border-radius:8px;display:block;background:#000;"></video>
        <div style="font-size:11px;color:var(--text-muted);margin-top:4px;">🎬 视频已生成 · ${escapeHtml(_genVideoLabel(data))}
            &nbsp;<a href="${escapeHtml(url)}" target="_blank" rel="noopener" style="color:var(--accent);">新窗口打开 ↗</a></div>
    </div>`;
}

function genVideoFailedHtml(data) {
    return `<div class="chat-gen-video" data-gen-video="${escapeHtml(data.request_id)}"
        style="padding:8px 12px;border-radius:8px;margin:6px 0;font-size:12px;color:var(--error);background:rgba(239,68,68,.08);">
        ❌ 视频生成失败：${escapeHtml(data.error || '未知原因')}</div>`;
}

/** 把聊天里这个请求的占位 / 旧结果换成最新状态；返回更新了几个 */
function _applyGenVideoResult(data) {
    const requestId = data?.request_id;
    if (!requestId) return 0;
    let touched = 0;
    document.querySelectorAll(`#chatMessages [data-gen-video="${CSS.escape(requestId)}"]`).forEach(el => {
        const controls = createRenderActions();
        controls.replace(el, data.status === 'done' ? genVideoDoneHtml(data) : genVideoFailedHtml(data));
        touched++;
    });
    return touched;
}

/** SSE video_generated（项目频道和全局频道都走这里） */
function onVideoGenerated(data) {
    if (!data || data.status === 'waiting' || data.status === 'running') return;
    const touched = _applyGenVideoResult(data);
    // 没有占位可换（切过会话 / 那条消息没带占位）：仍在同一个会话里，就补一条结果
    if (!touched && data.session_id && data.session_id === projectState.currentChatSessionId) {
        appendChatBubble('assistant', data.status === 'done'
            ? `🎬 视频已生成\n${_genVideoUrl(data.request_id)}`
            : `🎬 视频生成失败：${data.error || '未知原因'}`);
    }
    scrollChatToBottom();
}

/** 历史消息渲染出占位后查一次状态（刷新 / 切回会话时用） */
async function refreshGenVideo(requestId) {
    if (!document.querySelector(`#chatMessages [data-gen-video="${CSS.escape(requestId)}"]`)) return;
    try {
        const data = await api(`${_genVideoApiBase()}/video-requests/${encodeURIComponent(requestId)}`);
        if (data.status === 'waiting' || data.status === 'running') return;
        _applyGenVideoResult(data);
    } catch { /* 不在当前作用域（切了项目 / 会话）：占位保持原样 */ }
}

/**
 * 生视频参数确认卡。待确认 → 参数卡；已执行 → 生成中占位（再查一次状态）；已取消 → 摘要
 */
function renderGenerateVideoCard(controls, action) {
    if (action._message_id && action._state && action._state !== 'pending') {
        const requestId = _genVideoIdFromTag(action._result?.tag);
        if (action._state !== 'executed' || !requestId) return renderActionStateSummary(controls, action);
        setTimeout(() => refreshGenVideo(requestId), 0);
        return genVideoPendingHtml(requestId, _genVideoLabel(action));
    }
    const safeId = _nextCardId('genvideo');
    const provider = GEN_VIDEO_PROVIDERS[action.provider] ? action.provider : 'lightai';
    return `
    <div class="chat-action-card chat-confirm-card" id="${safeId}"
         data-message-id="${escapeHtml(action._message_id || '')}"
         style="border-left-color: var(--accent);">
        <div class="action-title">🎬 生视频参数确认</div>
        <div class="action-detail">
            <div class="confirm-req-meta" style="margin-bottom:6px;">画面描述</div>
            <textarea id="${safeId}_prompt" class="chat-genimg-prompt"
                style="width:100%;min-height:64px;background:var(--bg);color:var(--text);border:1px solid var(--border);border-radius:6px;padding:6px 8px;font-size:12px;resize:vertical;"
                >${escapeHtml(action.prompt || '')}</textarea>
            <div style="display:flex;gap:10px;margin-top:8px;flex-wrap:wrap;">
                ${_genVideoSelect(`${safeId}_provider`, '后端', Object.keys(GEN_VIDEO_PROVIDERS), provider)}
                ${_genVideoSelect(`${safeId}_duration`, '时长（秒）', GEN_VIDEO_DURATIONS, GEN_VIDEO_DURATIONS.includes(Number(action.duration)) ? Number(action.duration) : 5)}
                ${_genVideoSelect(`${safeId}_aspect`, '比例', GEN_VIDEO_ASPECTS, GEN_VIDEO_ASPECTS.includes(action.aspect_ratio) ? action.aspect_ratio : '16:9')}
                ${_genVideoSelect(`${safeId}_resolution`, '分辨率', GEN_VIDEO_RESOLUTIONS, GEN_VIDEO_RESOLUTIONS.includes(action.resolution) ? action.resolution : '720p')}
            </div>
            <label style="font-size:12px;color:var(--text);display:flex;align-items:center;gap:6px;margin-top:8px;">
                <input type="checkbox" id="${safeId}_useimg" ${action.use_image ? 'checked' : ''}> 用我最近上传的图作首帧
            </label>
            <div class="confirm-req-meta" style="margin-top:6px;">点「生成」后在后台排队生成，会消耗积分；完成后视频回到这里。</div>
        </div>
        <div class="confirm-req-btns" style="margin-top:10px;">
            <button class="btn btn-sm btn-primary" ${controls.click(() => doConfirmGenerateVideo(safeId))}>🎬 生成视频</button>
            <button class="btn btn-sm" ${controls.click((_event, node) => { node.closest('.chat-action-card').style.opacity='0.5'; node.closest('.chat-action-card').querySelectorAll('button').forEach(b=>b.disabled=true); })}>✗ 取消</button>
        </div>
    </div>`;
}

async function doConfirmGenerateVideo(cardId) {
    const controls = createRenderActions();
    const card = document.getElementById(cardId);
    if (!card) return;
    const val = (suffix, fallback) => document.getElementById(`${cardId}_${suffix}`)?.value || fallback;
    const prompt = val('prompt', '').trim();
    if (!prompt) { showToast('画面描述不能为空', 'error'); return; }
    const body = {
        prompt, provider: val('provider', 'lightai'),
        duration: Number(val('duration', '5')), aspect_ratio: val('aspect', '16:9'),
        resolution: val('resolution', '720p'),
        use_image: !!document.getElementById(`${cardId}_useimg`)?.checked,
        message_id: card.dataset.messageId || undefined,
        session_id: projectState.currentChatSessionId || undefined,
    };

    card.querySelectorAll('button').forEach(b => b.disabled = true);
    const btns = card.querySelector('.confirm-req-btns');
    if (btns) btns.innerHTML = '<span style="color:var(--text-muted);font-size:12px;">⏳ 提交中...</span>';

    try {
        const res = await api(`${_genVideoApiBase()}/confirm-generate-video`, { method: 'POST', body });
        const requestId = res.request_id || _genVideoIdFromTag(res.tag);
        if (!requestId) throw new Error('后端没有返回任务编号');
        showToast('生视频已入队', 'success');
        const cardRect = card.getBoundingClientRect();
        controls.replace(card, genVideoPendingHtml(requestId, _genVideoLabel(body)));
        flyToAiTasksMetric(cardRect, '🎬');
        scrollChatToBottom();
    } catch (e) {
        showToast(`提交失败: ${e.message}`, 'error');
        if (btns) controls.mount(btns, `<button class="btn btn-sm btn-primary" ${controls.click(() => doConfirmGenerateVideo(cardId))}>🎬 生成视频</button>
            <button class="btn btn-sm" ${controls.click((_event, node) => { node.closest('.chat-action-card').style.opacity='0.5'; node.closest('.chat-action-card').querySelectorAll('button').forEach(b=>b.disabled=true); })}>✗ 取消</button>`);
    }
}

/**
 * v0.19.x 主动诊断卡片：CI 构建失败后 AI 自动写到聊天的诊断 + "创建修复工单"按钮
 */
function renderCIBuildDiagnosisCard(controls, action) {
    if (!action) return '';
    const hasErrors = action.has_errors;
    const buildType = escapeHtml(action.build_type || '');
    const buildId = escapeHtml(action.build_id || '');
    const errors = action.errors || [];
    const errCount = action.error_count || 0;
    const warnCount = action.warning_count || 0;
    const borderColor = hasErrors ? 'var(--danger, var(--ads-c-ea4a5a))' : 'var(--warning)';
    const statusIcon = hasErrors ? '❌' : '⚠️';
    const typeLabel = {'ubt_compile':'UBT 编译','playtest':'Automation 测试','package_client':'RunUAT 打包'}[buildType] || buildType;

    let errHtml = '';
    if (errors.length > 0) {
        errHtml = `<div class="diag-errors">`;
        errors.slice(0, 5).forEach(e => {
            const fname = (e.file || '?').replace(/\\/g, '/').split('/').pop();
            const line = e.line || '?';
            const code = escapeHtml(e.code || '');
            const msg = escapeHtml((e.msg || '').slice(0, 120));
            const cat = escapeHtml(e.category || '');
            errHtml += `<div class="diag-error-row">
                <code class="diag-err-file">${escapeHtml(fname)}:${escapeHtml(String(line))}</code>
                ${code ? `<span class="diag-err-code">${code}</span>` : ''}
                ${cat ? `<span class="diag-err-cat">${cat}</span>` : ''}
                <span class="diag-err-msg">${msg}</span>
            </div>`;
        });
        if (errCount > 5) errHtml += `<div class="diag-more">…还有 ${errCount - 5} 个错误</div>`;
        errHtml += `</div>`;
    }

    const safeCardId = _nextCardId('diag');
    return `
    <div class="chat-action-card chat-ci-diagnosis" id="${safeCardId}"
         style="border-left-color: ${borderColor};"
         data-project-id="${escapeHtml(action.project_id || '')}"
         data-build-id="${buildId}"
         data-build-type="${buildType}"
         data-message-id="${escapeHtml(action._message_id || '')}">
        <div class="action-title">${statusIcon} ${typeLabel} 失败 &nbsp;<span style="font-size:11px; font-weight:400; color:var(--text-muted);">${errCount} errors · ${warnCount} warnings</span></div>
        ${errHtml}
        ${hasErrors ? `
        <div class="confirm-req-btns" style="margin-top:10px;">
            <button class="btn btn-sm btn-primary" ${controls.click(() => createCompileFixTask(safeCardId))}>
                🔧 让 DevAgent 自动修复
            </button>
            <a class="action-link" ${controls.click(() => switchTab('cicd'))}>查看完整日志 →</a>
        </div>` : ''}
    </div>`;
}

/** 用户点"让 DevAgent 自动修复"——创建修复工单并推进到 development 阶段 */
async function createCompileFixTask(cardId) {
    const controls = createRenderActions();
    const card = document.getElementById(cardId);
    if (!card || !projectState.currentProjectId) return;
    const btns = card.querySelector('.confirm-req-btns');
    if (btns) btns.innerHTML = '<span style="color:var(--text-muted);font-size:12px">⏳ 创建修复工单中...</span>';
    try {
        // 创建需求 + 工单
        const buildType = card.dataset.buildType || 'ubt_compile';
        const typeLabel = {'ubt_compile':'UBT 编译','playtest':'Automation 测试','package_client':'RunUAT 打包'}[buildType] || buildType;
        const res = await api(`/projects/${projectState.currentProjectId}/chat/confirm-create-requirement`, {
            method: 'POST',
            body: {
                title: `修复 ${typeLabel} 失败`,
                description: `手动 CI 触发的 ${typeLabel} 失败，请 DevAgent 分析错误并自动修复代码。`,
                priority: 'high',
                images: [],
            },
        });
        showToast(`修复工单已创建`, 'success');
        if (btns) controls.mount(btns, `<span style="color:var(--success);">✅ 修复工单已创建</span>
            <a class="action-link" ${controls.click(() => switchTab('board'))}>查看工单 →</a>`);
        // v0.19.1 action state 持久化
        const msgId = card.dataset.messageId || '';
        if (msgId) patchActionState(msgId, 'executed', {at: new Date().toISOString()});
        // 刷新看板
        setTimeout(() => { if (typeof loadRequirements === 'function') loadRequirements(); }, 500);
    } catch (e) {
        showToast(`创建失败: ${e.message}`, 'error');
        const btns2 = card.querySelector('.confirm-req-btns');
        if (btns2) controls.mount(btns2, `<button class="btn btn-sm btn-primary" ${controls.click(() => createCompileFixTask(cardId))}>🔧 让 DevAgent 自动修复</button>`);
    }
}

const _icebreakLaunchCards = {};

function _buildIcebreakEnvBgControlsHtml(controls, cardId, idx, state) {
    const running = !!(state && state.running);
    const inAdsBg = !!(state && state.in_ads_bg);
    const taskId = (state && state.task_id) || '';
    if (running) {
        const logOrAdoptBtn = inAdsBg
            ? `<button type="button" class="icebreak-env-link is-tasks" ${controls.click(() => _openTasksPanel())} title="查看后台任务实时输出日志">📋 后台日志</button>`
            : `<button type="button" class="icebreak-env-link is-tasks" ${controls.click(() => startIcebreakEnvService(cardId, idx, { forceRestart: true }))} title="重启并纳入 ADS 后台任务面板采集实时日志">🔄 托管重启</button>`;
        const stopBtn = `<button type="button" class="icebreak-env-link is-stop" ${controls.click(() => stopIcebreakEnvService(cardId, idx, taskId))} title="停止该后台服务">⏹ 停止</button>`;
        return `${logOrAdoptBtn}${stopBtn}`;
    }
    return `<button type="button" class="icebreak-env-link is-start" ${controls.click(() => startIcebreakEnvService(cardId, idx))}>▶️ 后台启动</button>`;
}

function _buildIcebreakEnvWebLinksHtml(controls, cardId, idx, entry, projectName) {
    const pName = projectName || '项目';
    const label = entry.label || entry.id || '服务';
    const url = entry.url || '';
    const docsUrl = entry.docs_url || '';
    const port = entry.port || '';
    const shortHost = url.replace(/^https?:\/\//, '');
    const links = [];

    if (entry.kind === 'frontend' && url) {
        links.push(
            `<button type="button" class="icebreak-env-link is-web-primary" ${controls.click(() => openIcebreakWebUrl(cardId, idx, url, pName + ' · ' + label))} title="在右侧网页 Tab 中打开前台页面（若未启动将自动拉起）">🌐 前台访问 (${escapeHtml(shortHost)})</button>`,
            `<a class="icebreak-env-link is-ext" href="${escapeHtml(url)}" target="_blank" rel="noopener" title="在系统浏览器新标签打开">↗</a>`
        );
    } else if (docsUrl) {
        links.push(
            `<button type="button" class="icebreak-env-link is-web" ${controls.click(() => openIcebreakWebUrl(cardId, idx, docsUrl, pName + ' · API 文档'))} title="在右侧网页 Tab 打开 FastAPI Swagger 文档">📖 API 文档 (:${escapeHtml(String(port))}/docs)</button>`,
            `<a class="icebreak-env-link is-ext" href="${escapeHtml(docsUrl)}" target="_blank" rel="noopener" title="在系统浏览器打开 API 文档">↗</a>`
        );
    } else if (url) {
        links.push(
            `<button type="button" class="icebreak-env-link is-web" ${controls.click(() => openIcebreakWebUrl(cardId, idx, url, pName + ' · ' + label))}>🌐 前台访问 (${escapeHtml(shortHost)})</button>`
        );
    }
    return links.join('');
}

function renderIcebreakCard(controls, action) {
    const cardId = _nextCardId('icebreak');
    const options = Array.isArray(action.options) ? action.options : [];
    const chips = options.map((o, i) => {
        const prompt = encodeURIComponent(o.prompt || o.label || '');
        const hint = o.hint ? `<span class="icebreak-hint">${escapeHtml(o.hint)}</span>` : '';
        return `<button type="button" class="icebreak-option" ${controls.click(() => pickIcebreakOption(prompt))}>
            <span class="icebreak-idx">${i + 1}</span>
            <span class="icebreak-label">${escapeHtml(o.label || '')}</span>
            ${hint}
        </button>`;
    }).join('');
    const title = action.title || (action.is_existing ? '🧭 建议的切入方向（现有工程）' : '🧭 建议的开发方向');

    const launchEntries = Array.isArray(action.launch_entries) ? action.launch_entries : [];
    const entryFiles = Array.isArray(action.entry_files) ? action.entry_files : [];
    let envSectionHtml = '';

    if (launchEntries.length > 0 || entryFiles.length > 0) {
        _icebreakLaunchCards[cardId] = {
            projectName: action.project_name || '',
            entries: launchEntries,
            states: {},
        };

        const filesHtml = entryFiles.length > 0
            ? `<div class="icebreak-env-files">
                <span>📂 识别到入口文件：</span>
                ${entryFiles.map(f => `<span class="icebreak-env-file-chip" ${controls.click(() => { if(typeof openRepoFileFromChat==='function')openRepoFileFromChat(f); })} title="点击在工作区 Tab 预览 ${escapeHtml(f)}">📄 ${escapeHtml(f)}</span>`).join('')}
               </div>`
            : '';

        const itemsHtml = launchEntries.map((entry, idx) => {
            const icon = entry.kind === 'frontend' ? '🖥️' : '⚙️';
            const portBadge = entry.port ? `<span class="icebreak-env-port">:${escapeHtml(String(entry.port))}</span>` : '';
            const bgCtrls = _buildIcebreakEnvBgControlsHtml(controls, cardId, idx, null);
            const webLinks = _buildIcebreakEnvWebLinksHtml(controls, cardId, idx, entry, action.project_name);
            return `
            <div class="icebreak-env-item" id="${cardId}_item_${idx}" data-running="0">
                <div class="icebreak-env-info">
                    <div class="icebreak-env-name-row">
                        <span>${icon} ${escapeHtml(entry.label || entry.id || '服务')}</span>
                        ${portBadge}
                        <span class="icebreak-env-badge is-checking" id="${cardId}_badge_${idx}">⏳ 检测状态...</span>
                    </div>
                    <div class="icebreak-env-cmd" title="${escapeHtml((entry.cwd ? '[' + entry.cwd + '] ' : '') + (entry.command || ''))}">
                        ${escapeHtml(entry.entry_file ? entry.entry_file + ' → ' : '')}${escapeHtml(entry.command || '')}
                    </div>
                </div>
                <div class="icebreak-env-actions">
                    <span id="${cardId}_bg_${idx}" style="display:inline-flex;gap:6px;align-items:center;">${bgCtrls}</span>
                    ${webLinks}
                </div>
            </div>`;
        }).join('');

        envSectionHtml = `
        <div class="icebreak-env-section" id="${cardId}_env">
            <div class="icebreak-env-header">
                <div class="icebreak-env-title">🚀 环境启动入口与前台访问</div>
                <div style="display:flex;gap:6px;align-items:center;">
                    <button type="button" class="icebreak-env-link" ${controls.click(() => refreshIcebreakEnvStatus(cardId, true))} title="检测后台服务端口运行状态">🔄 刷新状态</button>
                    ${launchEntries.length > 0 ? `<button type="button" class="icebreak-env-link is-start" id="${cardId}_start_all" ${controls.click(() => startAllIcebreakEnvServices(cardId))}>▶️ 一键后台启动</button>` : ''}
                </div>
            </div>
            ${filesHtml}
            <div class="icebreak-env-list">${itemsHtml}</div>
        </div>`;

        setTimeout(() => refreshIcebreakEnvStatus(cardId, false), 80);
    }

    return `
    <div class="chat-action-card chat-icebreak-card" id="${cardId}" style="border-left-color:var(--primary);">
        <div class="action-title">${escapeHtml(title)}</div>
        <div class="action-detail" style="margin-bottom:8px;">${escapeHtml(action.analysis || '')}</div>
        ${envSectionHtml}
        <div class="icebreak-options">${chips}</div>
        <div class="icebreak-foot">可先在上方启动后台服务或点击「前台访问」打开预览 Tab；点下方任一方向即发送给助手。</div>
    </div>`;
}

async function refreshIcebreakEnvStatus(cardId, showFeedback = false) {
    const controls = createRenderActions();
    const cfg = _icebreakLaunchCards[cardId];
    if (!cfg || !projectState.currentProjectId) return;
    const ports = cfg.entries.map(e => e.port).filter(Boolean).join(',');
    try {
        const res = await api(`/projects/${projectState.currentProjectId}/chat/env-services/status?ports=${encodeURIComponent(ports)}`);
        const services = (res && res.services) || {};
        let allRunning = cfg.entries.length > 0;
        cfg.entries.forEach((entry, idx) => {
            const st = services[String(entry.port)] || { running: false, in_ads_bg: false };
            cfg.states[idx] = st;
            if (!st.running) allRunning = false;

            const itemEl = document.getElementById(`${cardId}_item_${idx}`);
            const badgeEl = document.getElementById(`${cardId}_badge_${idx}`);
            const bgEl = document.getElementById(`${cardId}_bg_${idx}`);
            if (itemEl) {
                itemEl.dataset.running = st.running ? '1' : '0';
                itemEl.classList.toggle('is-running', !!st.running);
            }
            if (badgeEl) {
                if (st.running) {
                    badgeEl.className = 'icebreak-env-badge is-running';
                    badgeEl.textContent = st.in_ads_bg ? '🟢 已启动 (后台运行中)' : '🟢 已启动 (端口就绪)';
                } else {
                    badgeEl.className = 'icebreak-env-badge is-stopped';
                    badgeEl.textContent = '⚪ 未启动';
                }
            }
            if (bgEl) {
                controls.mount(bgEl, _buildIcebreakEnvBgControlsHtml(controls, cardId, idx, st));
            }
        });
        const startAllBtn = document.getElementById(`${cardId}_start_all`);
        if (startAllBtn) {
            if (allRunning) {
                startAllBtn.className = 'icebreak-env-link is-tasks';
                startAllBtn.innerHTML = '🟢 全部已启动 · 查看后台';
                startAllBtn.onclick = () => { if (typeof _openTasksPanel === 'function') _openTasksPanel(); };
            } else {
                startAllBtn.className = 'icebreak-env-link is-start';
                startAllBtn.innerHTML = '▶️ 一键后台启动';
                startAllBtn.onclick = () => startAllIcebreakEnvServices(cardId);
            }
        }
        if (showFeedback && typeof showToast === 'function') {
            showToast('已刷新环境启动状态', 'info');
        }
    } catch (e) {
        console.warn('[icebreak env status]', e);
    }
}

async function startIcebreakEnvService(cardId, idx, opts = {}) {
    const cfg = _icebreakLaunchCards[cardId];
    if (!cfg || !cfg.entries[idx] || !projectState.currentProjectId) return false;
    const entry = cfg.entries[idx];
    const badgeEl = document.getElementById(`${cardId}_badge_${idx}`);
    const bgEl = document.getElementById(`${cardId}_bg_${idx}`);
    if (badgeEl) {
        badgeEl.className = 'icebreak-env-badge is-checking';
        badgeEl.textContent = '⏳ 正在后台拉起...';
    }
    if (bgEl) {
        const btn = bgEl.querySelector('button');
        if (btn) { btn.disabled = true; btn.textContent = '⏳ 启动中...'; }
    }
    try {
        const title = `${cfg.projectName || 'Project'} ${entry.label || entry.id || 'Service'} (:${entry.port || ''})`;
        const res = await api(`/projects/${projectState.currentProjectId}/chat/env-services/start`, {
            method: 'POST',
            body: {
                command: entry.command,
                cwd: entry.cwd || '',
                title,
                port: entry.port || 0,
                force_restart: !!opts.forceRestart,
            },
        });
        await refreshIcebreakEnvStatus(cardId, false);
        if (typeof _syncRunningCliTasksForProject === 'function') {
            _syncRunningCliTasksForProject(projectState.currentProjectId);
        }
        if (!opts.silentToast && typeof showToast === 'function') {
            if (res && res.already_running) {
                showToast(`${entry.label} 已经在运行中 (:${entry.port})`, 'info');
            } else if (res && res.running) {
                showToast(`${entry.label} 已在后台启动 (:${entry.port})`, 'success');
            } else {
                showToast(`${entry.label} 启动异常，请打开后台任务查看日志`, 'warning');
            }
        }
        return !!(res && res.running);
    } catch (e) {
        if (typeof showToast === 'function') showToast(`启动失败: ${e.message}`, 'error');
        await refreshIcebreakEnvStatus(cardId, false);
        return false;
    }
}

async function stopIcebreakEnvService(cardId, idx, taskId = '') {
    const cfg = _icebreakLaunchCards[cardId];
    if (!cfg || !cfg.entries[idx] || !projectState.currentProjectId) return;
    const entry = cfg.entries[idx];
    const badgeEl = document.getElementById(`${cardId}_badge_${idx}`);
    if (badgeEl) {
        badgeEl.className = 'icebreak-env-badge is-checking';
        badgeEl.textContent = '⏳ 停止中...';
    }
    try {
        await api(`/projects/${projectState.currentProjectId}/chat/env-services/stop`, {
            method: 'POST',
            body: { task_id: taskId, port: entry.port || 0 },
        });
        await refreshIcebreakEnvStatus(cardId, false);
        if (typeof _syncRunningCliTasksForProject === 'function') {
            _syncRunningCliTasksForProject(projectState.currentProjectId);
        }
        if (typeof showToast === 'function') {
            showToast(`已停止 ${entry.label}`, 'info');
        }
    } catch (e) {
        if (typeof showToast === 'function') showToast(`停止失败: ${e.message}`, 'error');
        await refreshIcebreakEnvStatus(cardId, false);
    }
}

async function startAllIcebreakEnvServices(cardId) {
    const cfg = _icebreakLaunchCards[cardId];
    if (!cfg || !Array.isArray(cfg.entries)) return;
    const startAllBtn = document.getElementById(`${cardId}_start_all`);
    if (startAllBtn) {
        startAllBtn.disabled = true;
        startAllBtn.textContent = '⏳ 正在启动全部服务...';
    }
    for (let i = 0; i < cfg.entries.length; i++) {
        const st = cfg.states[i];
        if (!st || !st.running) {
            await startIcebreakEnvService(cardId, i, { silentToast: true });
        }
    }
    if (startAllBtn) startAllBtn.disabled = false;
    await refreshIcebreakEnvStatus(cardId, false);
    if (typeof showToast === 'function') {
        showToast('后台服务已全部启动，可点击「前台访问」打开页面', 'success');
    }
}

async function openIcebreakWebUrl(cardId, idx, url, title) {
    if (!url) return;
    const itemEl = document.getElementById(`${cardId}_item_${idx}`);
    const isRunning = itemEl ? itemEl.dataset.running === '1' : true;
    if (!isRunning) {
        if (typeof showToast === 'function') {
            showToast('检测到该服务尚未启动，正在后台自动拉起并打开页面...', 'info');
        }
        await startIcebreakEnvService(cardId, idx, { silentToast: true });
    }
    if (typeof openWebTabFromChat === 'function') {
        openWebTabFromChat(url, title);
    } else if (typeof adsShell !== 'undefined' && typeof adsShell.openMain === 'function') {
        try { _exitChatFullscreenSoft(); } catch {}
        try { adsShell.openRight({ tab: 'chat' }); } catch {}
        try { adsShell.remountChatToWorkbench(); } catch {}
        adsShell.openMain({ type: 'web', url, title: title || _webTabTitle(url) });
    } else {
        window.open(url, '_blank', 'noopener');
    }
}

function pickIcebreakOption(encodedPrompt) {
    let text = '';
    try { text = decodeURIComponent(encodedPrompt || ''); } catch { text = encodedPrompt || ''; }
    if (!text.trim()) return;
    const input = document.getElementById('chatInput');
    if (input) {
        input.value = text;
        autoResizeChatInput();
    }
    if (typeof sendChatMessage === 'function') sendChatMessage();
}

function renderUEFrameworkCard(controls, action) {
    // v0.19.1：若该消息已有 action_state=executed / cancelled，直接渲染摘要卡（替代 localStorage）
    if (action._message_id && action._state && action._state !== 'pending') {
        return renderActionStateSummary(controls, action);
    }

    const safeId = 'ueframework_' + Date.now();
    const engines = action.engines || [];
    const altTemplates = action.alternative_templates || [];

    // 刷新回来的旧卡片：若本项目之前已成功生成过，顶部加提示 + 按钮文案改覆盖
    // （保留 localStorage 兜底以防老消息没持久化 state）
    const prevDone = _ueFwReadDone(action.project_id);
    const doneBanner = prevDone
        ? `<div class="ue-fw-done-banner">
             ⚠️ 该项目最近已生成过 <code>${escapeHtml(prevDone.template || '?')}</code>
             → <code>${escapeHtml(prevDone.project_name || '?')}</code>
             · commit <code>${escapeHtml(prevDone.commit || '?')}</code>
             · ${_ueFwRelTime(prevDone.at)}
             <div class="ue-fw-done-hint">再次确认会<b>覆盖</b>当前代码并产生新 commit。如果只是刷新页面，请点"✗ 取消"。</div>
           </div>`
        : '';
    const confirmText = prevDone ? '⚠ 覆盖重新生成' : '✓ 确认生成';

    const engineOptions = engines.map((e, i) => {
        const sel = e.recommended ? 'selected' : '';
        const ubt = e.has_ubt ? '' : ' (缺 UBT)';
        return `<option value="${escapeHtml(e.path)}" ${sel}>${escapeHtml(e.version)} [${e.type}]${ubt} — ${escapeHtml(e.path)}</option>`;
    }).join('');

    const templateOptions = altTemplates.map(t => {
        const sel = t === action.recommended_template ? 'selected' : '';
        return `<option value="${escapeHtml(t)}" ${sel}>${escapeHtml(t)}</option>`;
    }).join('');

    const warningsHtml = (action.warnings || []).length > 0
        ? `<div class="ue-framework-warnings">
             ${action.warnings.map(w => `<div>⚠️ ${escapeHtml(w)}</div>`).join('')}
           </div>`
        : '';

    // 有 prevDone 时强制 allow_overwrite=true（因为项目里已有生成的代码）
    const allowOverwrite = !action.repo_is_empty || !!prevDone;

    return `
    <div class="chat-action-card chat-ue-framework-card" id="${safeId}"
         data-project-id="${escapeHtml(action.project_id || '')}"
         data-project-name-target="${escapeHtml(action.project_name_target || '')}"
         data-target-dir="${escapeHtml(action.target_dir || '')}"
         data-allow-overwrite-default="${allowOverwrite ? '1' : '0'}"
         data-message-id="${escapeHtml(action._message_id || '')}"
         data-recommended-template="${escapeHtml(action.recommended_template || '')}">
        <div class="action-title">🎮 UE 框架方案（请确认）</div>
        ${doneBanner}
        <div class="action-detail">
            <div class="ue-fw-row">
                <span class="ue-fw-label">项目名</span>
                <input id="${safeId}_name" type="text" class="ue-fw-input" value="${escapeHtml(action.project_name_target || '')}" />
                <span class="ue-fw-hint">作为 rename 目标（类名/模块名）</span>
            </div>
            <div class="ue-fw-row">
                <span class="ue-fw-label">引擎</span>
                <select id="${safeId}_engine" class="ue-fw-input">${engineOptions}</select>
            </div>
            <div class="ue-fw-row">
                <span class="ue-fw-label">模板</span>
                <select id="${safeId}_template" class="ue-fw-input">${templateOptions}</select>
                <span class="ue-fw-hint">${escapeHtml(action.template_reason || '')}</span>
            </div>
            <div class="ue-fw-row">
                <span class="ue-fw-label">目标仓库</span>
                <code class="ue-fw-code">${escapeHtml(action.target_dir || '')}</code>
                ${action.repo_is_empty
                    ? '<span class="ue-fw-tag ok">空</span>'
                    : '<span class="ue-fw-tag warn">已有内容</span>'}
            </div>
            <div class="ue-fw-row">
                <label class="ue-fw-checkbox">
                    <input id="${safeId}_overwrite" type="checkbox" ${allowOverwrite ? 'checked' : ''} />
                    覆盖已有文件（allow_overwrite）
                </label>
                <label class="ue-fw-checkbox">
                    <input id="${safeId}_assets" type="checkbox" checked />
                    拷贝 Content/ 资产（.uasset）
                </label>
                ${action.install_ucp_available ? `<label class="ue-fw-checkbox" title="安装 UnrealClientProtocol 插件，让 AI 能直接操控运行中的 UE Editor（读写 Actor/属性/蓝图）">
                    <input id="${safeId}_ucp" type="checkbox" />
                    🤖 启用编辑态 AI 控制（UCP 插件）
                </label>` : ''}
            </div>
            ${warningsHtml}
        </div>
        <div class="confirm-req-btns">
            <button class="btn btn-sm ${prevDone ? 'btn-danger' : 'btn-primary'}" ${controls.click(() => doInstantiateUEFramework(safeId))}>${confirmText}</button>
            <button class="btn btn-sm" ${controls.click(() => doCancelUEFramework(safeId))}>✗ 取消</button>
        </div>
    </div>`;
}

async function doInstantiateUEFramework(cardId) {
    const controls = createRenderActions();
    const card = document.getElementById(cardId);
    if (!card) return;
    const projectId = card.dataset.projectId;
    if (!projectId) { showToast('缺 project_id', 'error'); return; }

    const engine = document.getElementById(`${cardId}_engine`)?.value || '';
    const template = document.getElementById(`${cardId}_template`)?.value || '';
    const projectName = (document.getElementById(`${cardId}_name`)?.value || '').trim();
    const allowOverwrite = document.getElementById(`${cardId}_overwrite`)?.checked;
    const copyAssets = document.getElementById(`${cardId}_assets`)?.checked;
    const installUcp = document.getElementById(`${cardId}_ucp`)?.checked || false;

    if (!engine || !template || !projectName) {
        showToast('引擎/模板/项目名不能为空', 'error'); return;
    }
    if (!/^[A-Za-z][A-Za-z0-9_]*$/.test(projectName)) {
        showToast('项目名需首字母 + 字母/数字/下划线', 'error'); return;
    }

    card.querySelectorAll('button').forEach(b => b.disabled = true);
    showToast('正在生成 UE 骨架…', 'info');
    try {
        const r = await requestRaw(`/api/projects/${projectId}/ue-framework/instantiate`, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({
                template_name: template,
                engine_path: engine,
                project_name: projectName,
                allow_overwrite: !!allowOverwrite,
                copy_content_assets: !!copyAssets,
                install_ucp: !!installUcp,
            }),
        });
        if (!r.ok) {
            const err = await r.json().catch(() => ({detail: r.statusText}));
            throw new Error(err.detail || r.statusText);
        }
        const d = await r.json();
        const doneInfo = {
            template: d.template,
            project_name: d.project_name,
            commit: d.git_commit,
            files: d.files_created,
            at: new Date().toISOString(),
        };
        // 新路径：PATCH action_state → executed（持久化到 chat_messages）
        const msgId = card.dataset.messageId || '';
        if (msgId) {
            patchActionState(msgId, 'executed', doneInfo);
        } else {
            // 兜底：老消息没 message_id，保留 localStorage 指纹
            _ueFwWriteDone(projectId, doneInfo);
        }
        showToast(`✓ 生成完成：${d.files_created} 文件 (${d.template})${d.git_commit ? ' [' + d.git_commit + ']' : ''}`, 'success');
        // 替换卡片为成功提示
        // 把 onclick 的参数先存到 data-* 避免引号嵌套导致 HTML 断裂
        const resultId = _nextCardId('uefwres');
        controls.mount(card, `
            <div class="action-title" style="color:var(--success);">✓ UE 框架已生成</div>
            <div class="action-detail">
                <div class="ue-fw-row"><span class="ue-fw-label">模板</span><code class="ue-fw-code">${escapeHtml(d.template)}</code></div>
                <div class="ue-fw-row"><span class="ue-fw-label">项目名</span><code class="ue-fw-code">${escapeHtml(d.project_name)}</code></div>
                <div class="ue-fw-row"><span class="ue-fw-label">引擎</span><code class="ue-fw-code">${escapeHtml(d.engine_version || '')}</code></div>
                <div class="ue-fw-row"><span class="ue-fw-label">文件数</span><span>${d.files_created} <span class="ue-fw-hint">(skip ${d.files_skipped || 0})</span></span></div>
                <div class="ue-fw-row"><span class="ue-fw-label">.uproject</span><code class="ue-fw-code">${escapeHtml(d.uproject_path)}</code></div>
                ${d.git_commit ? `<div class="ue-fw-row"><span class="ue-fw-label">Git commit</span><code class="ue-fw-code">${escapeHtml(d.git_commit)}</code></div>` : ''}
            </div>
            <div class="ue-fw-actions" id="${resultId}"
                 data-project-id="${escapeHtml(projectId)}"
                 data-engine="${escapeHtml(engine)}"
                 data-project-name="${escapeHtml(projectName)}">
                <button class="btn btn-sm btn-primary" ${controls.click(() => doBaselineCompileFromCard(resultId))}>🔧 跑基线编译</button>
                <button class="btn btn-sm" ${controls.click(() => doRunPlaytestFromCard(resultId))}>🎮 跑 Playtest</button>
                <span class="ue-fw-hint" style="margin-left:8px;">编译 2-5 min · Playtest 3-5 min，均流式推日志</span>
            </div>`);
    } catch (e) {
        showToast(`生成失败：${e.message}`, 'error');
        card.querySelectorAll('button').forEach(b => b.disabled = false);
    }
}

function doCancelUEFramework(cardId) {
    const card = document.getElementById(cardId);
    if (!card) return;
    card.innerHTML = '<div class="action-title" style="color:var(--text-muted);">✗ 已取消</div>';
    // 持久化 cancelled，刷新后不再出按钮
    const msgId = card.dataset.messageId || '';
    if (msgId) {
        patchActionState(msgId, 'cancelled', { at: new Date().toISOString() });
    }
}

async function doBaselineCompileFromCard(blockId) {
    const el = document.getElementById(blockId);
    if (!el) return;
    return doBaselineCompile(el.dataset.projectId, el.dataset.engine, el.dataset.projectName);
}

async function doBaselineCompile(projectId, enginePath, projectName) {
    try {
        const r = await requestRaw(`/api/projects/${projectId}/ue-framework/baseline-compile`, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({
                engine_path: enginePath,
                target_name: `${projectName}Editor`,
                timeout_seconds: 600,
            }),
        });
        if (!r.ok) {
            const err = await r.json().catch(() => ({detail: r.statusText}));
            throw new Error(err.detail || r.statusText);
        }
        // 触发后走 CI 策略，在「最近构建」留记录，可点详情查日志
        showToast('🔧 UBT 编译已触发，可在「交付 & 环境 → 最近构建」查看进度和日志', 'info');
        // 若当前在「交付 & 环境」页则刷新构建列表
        setTimeout(() => { if (document.getElementById('tab-delivery')?.style.display !== 'none') loadDeliveryPage(); }, 2000);
    } catch (e) {
        showToast(`编译触发失败：${e.message}`, 'error');
    }
}

/** v0.19 Phase ②：从卡片触发 UE Automation 冒烟测试 */
async function doRunPlaytestFromCard(blockId) {
    const el = document.getElementById(blockId);
    if (!el) return;
    return doRunUEPlaytest(el.dataset.projectId, el.dataset.engine);
}

/** v0.19 Phase ②：POST /run-playtest，结果通过 SSE ue_playtest_* 事件回流 */
/** v0.19.x：把 UE 运行截图展示到项目 AI 聊天面板 */
function _showUEScreenshotsInChat(screenshotPaths) {
    if (!projectState.currentProjectId || !screenshotPaths || screenshotPaths.length === 0) return;
    // 截图路径转成 /api 可访问的 URL（走 git/file-raw 或 file-raw 端点）
    const imgs = screenshotPaths.map(p => {
        // 路径形如 D:\Projects\TestFPS\screenshots\ue_preview_xxx.png
        // 用 file-raw API：GET /api/projects/{pid}/git/file-raw?path=<rel>
        // 由于截图在 git repo 外面，走专用 /api/screenshots 端点
        const fname = p.replace(/\\/g, '/').split('/').pop();
        return `/api/projects/${projectState.currentProjectId}/screenshots/${encodeURIComponent(fname)}`;
    });
    appendChatBubble('assistant',
        `📸 **游戏运行截图** (${screenshotPaths.length} 张)\n` +
        `路径：${screenshotPaths.map(p => '`' + p.split(/[\\/]/).pop() + '`').join(', ')}`,
        null, null, imgs
    );
}

async function doRunUEPlaytest(projectId, enginePath, testFilter = 'Project.') {
    try {
        const r = await requestRaw(`/api/projects/${projectId}/ue-framework/run-playtest`, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({
                engine_path: enginePath,
                test_filter: testFilter,
                timeout_seconds: 600,
            }),
        });
        if (!r.ok) {
            const err = await r.json().catch(() => ({detail: r.statusText}));
            throw new Error(err.detail || r.statusText);
        }
        showToast('🎮 UE Automation 已在后台启动，日志会实时推到"操作日志"面板', 'info');
    } catch (e) {
        showToast(`Playtest 触发失败：${e.message}`, 'error');
    }
}

async function startTicket(ticketId) {
    try {
        await api(`/projects/${projectState.currentProjectId}/tickets/${ticketId}/start`, { method: 'POST' });
        showToast('工单已启动，Agent 开始处理', 'success');
        closeDrawer();
        setTimeout(refreshBoard, 1000);
    } catch (e) {
        showToast(`启动失败: ${e.message}`, 'error');
    }
}

async function reworkTicket(ticketId) {
    if (!projectState.currentProjectId) return;

    // 1. 查下游依赖工单（打回前先知道级联范围）
    let downstream = [];
    try {
        const res = await api(`/projects/${projectState.currentProjectId}/tickets/${ticketId}/downstream`);
        downstream = (res && res.tickets) || [];
    } catch (e) {
        console.warn('查下游失败（不阻断打回）', e);
    }

    // 2. 填打回原因
    const reason = prompt('请输入打回重做的原因（将触发返工修复，重新走 验收→部署）：');
    if (!reason || !reason.trim()) return;

    // 3. 有下游 → 弹确认框列出级联范围
    if (downstream.length) {
        const list = downstream.map(t =>
            `  · ${t.title || ('#' + String(t.id || '').slice(-6))}（${t.status === 'deployed' ? '已部署' : t.status}）`
        ).join('\n');
        if (!confirm(
            `打回将级联打回以下 ${downstream.length} 个下游依赖工单：\n\n${list}\n\n确定打回全部？`
        )) return;
    }

    // 4. 级联打回
    try {
        const res = await api(`/projects/${projectState.currentProjectId}/tickets/${ticketId}/reject`, {
            method: 'POST',
            body: { reason: reason.trim(), source: 'human', cascade: true },
        });
        const n = (res && res.cascaded && res.cascaded.length) || 0;
        showToast(`已打回重做${n ? `，${n} 个下游工单已回到待执行队列（等前置完成后自动开始）` : ''}`, 'success');
        closeDrawer();
        refreshBoard();
        if (typeof ticketState.currentTimelineTicketId !== 'undefined' && ticketState.currentTimelineTicketId === ticketId) {
            refreshTimeline(ticketId);
        }
    } catch (e) {
        showToast(`打回失败: ${e.message}`, 'error');
    }
}

async function cancelTicket(ticketId) {
    if (!projectState.currentProjectId) return;
    let plan = { has_changes: false, files: [], file_count: 0, strategy: 'none' };
    try {
        plan = await api(`/projects/${projectState.currentProjectId}/tickets/${ticketId}/revert-preview`);
    } catch (e) {
        console.warn('revert-preview failed', e);
    }

    let doRevert = false;
    const strategy = plan.strategy || (plan.has_changes ? 'git' : 'none');
    const strategyLabel = strategy === 'checkpoint' ? 'Checkpoint 快照还原'
        : strategy === 'git' ? 'Git 路径回滚' : '';

    if (plan && plan.has_changes) {
        const files = plan.files || [];
        const show = files.slice(0, 12).map(f => `  · ${f}`).join('\n');
        const more = files.length > 12 ? `\n  …另有 ${files.length - 12} 个文件` : '';
        const osLine = plan.openspec_path ? `\n  · ${plan.openspec_path}/（OpenSpec）` : '';
        const msg =
            `取消工单并回滚本单改动？\n\n` +
            `策略：${strategyLabel}\n` +
            `将恢复/删除 ${plan.file_count || files.length} 个文件` +
            (plan.openspec_path ? ' + OpenSpec change' : '') +
            `：\n${show}${more}${osLine}\n\n` +
            `确定 = 取消并回滚\n取消 = 再选是否仅取消状态`;
        if (confirm(msg)) {
            doRevert = true;
        } else if (!confirm('仅取消工单、保留仓库里的代码改动？')) {
            return;
        }
    } else {
        if (!confirm('确定取消此工单？（未检测到可回滚的文件记录）')) return;
    }

    try {
        const q = doRevert ? '?revert=true' : '';
        const res = await api(`/projects/${projectState.currentProjectId}/tickets/${ticketId}${q}`, { method: 'DELETE' });
        if (doRevert && res?.revert) {
            const rv = res.revert;
            const strat = rv.strategy === 'checkpoint' ? 'Checkpoint'
                : rv.strategy === 'git' ? 'Git' : (rv.strategy || '');
            const n = rv.file_count ?? ((rv.restored || []).length + (rv.deleted || []).length + (rv.files || []).length);
            const errN = (rv.errors || []).length;
            const skN = (rv.skipped || []).length;
            let msg = res?.message || `已取消并回滚（${strat || '未知策略'}）`;
            if (strat) msg = `已取消 · ${strat} 还原 ${n} 项`;
            if (skN || errN) msg += `（跳过 ${skN}，错误 ${errN}）`;
            showToast(msg, errN ? 'warning' : 'info');
        } else {
            showToast(res?.message || (doRevert ? '已取消并回滚' : '工单已取消'), 'info');
        }
        // 取消后不关右侧工作台：切到 AI 会话（分屏则聚焦对话半边）
        try { _stopTicketActionProgress(); } catch {}
        if (typeof adsShell !== 'undefined' && adsShell.isProjectShell?.()) {
            if (typeof adsShell.setRightTab === 'function') {
                adsShell.setRightTab('chat');
            } else {
                adsShell.openRight({ tab: 'chat' });
            }
        } else {
            // 旧抽屉：关抽屉即可（无独立 AI 半屏）
            closeDrawer();
        }
        refreshBoard();
    } catch (e) {
        showToast(`取消失败: ${e.message}`, 'error');
    }
}

function toggleArtifactContent(el) {
    const content = el.querySelector('.artifact-content');
    if (content) {
        content.style.display = content.style.display === 'none' ? 'block' : 'none';
    }
}

function toggleCollapsible(blockId) {
    const block = document.getElementById(blockId);
    if (!block) return;
    const preview = block.querySelector('.collapsible-preview');
    const toggle = block.querySelector('.collapsible-toggle');
    if (!preview || !toggle) return;
    const isExpanded = preview.classList.contains('expanded');
    if (isExpanded) {
        preview.classList.remove('expanded');
        toggle.classList.remove('expanded');
        toggle.innerHTML = '<span>展开查看</span><span class="toggle-arrow">▼</span>';
    } else {
        preview.classList.add('expanded');
        toggle.classList.add('expanded');
        toggle.innerHTML = '<span>收起</span><span class="toggle-arrow">▼</span>';
    }
}



/** 工单抽屉滚动位置：最大化搬 DOM / 切 Tab 都会把 scrollTop 归零，按工单记住再还回去。 */
const _ticketDrawerScrollPos = Object.create(null);

let _ticketDrawerScrollRestoreTimer = 0;
let _ticketDrawerScrollRestoreGen = 0;

function _ticketDrawerScrollEl() {
    return document.getElementById('drawerBody');
}

function _ticketDrawerScrollTicketId() {
    return ticketState.currentTimelineTicketId || (typeof chatState.chatCurrentTicketId !== 'undefined' ? chatState.chatCurrentTicketId : '') || '';
}

function _ticketDrawerScrollSnapshot(el) {
    const node = el || _ticketDrawerScrollEl();
    if (!node) return { top: 0, max: 0, ratio: 0 };
    const max = Math.max(0, node.scrollHeight - node.clientHeight);
    const top = node.scrollTop || 0;
    return { top, max, ratio: max > 0 ? top / max : 0 };
}

function _saveTicketDrawerScroll() {
    const el = _ticketDrawerScrollEl();
    const tid = _ticketDrawerScrollTicketId();
    const snap = _ticketDrawerScrollSnapshot(el);
    if (tid && !ticketState.ticketDrawerScrollRestoring) _ticketDrawerScrollPos[tid] = snap;
    return snap;
}

function _applyTicketDrawerScroll(el, snap) {
    if (!el || snap == null) return;
    const max = Math.max(0, el.scrollHeight - el.clientHeight);
    let y = 0;
    if (typeof snap === 'number') {
        y = snap;
    } else if (typeof snap === 'object') {
        if (snap.max > 0 && Math.abs(max - snap.max) > 48) {
            y = Math.round((snap.ratio || 0) * max);
        } else {
            y = snap.top || 0;
        }
    }
    y = Math.max(0, Math.min(max, y));
    if (el.scrollTop !== y) el.scrollTop = y;
}

function _restoreTicketDrawerScroll(explicitSnap) {
    const el = _ticketDrawerScrollEl();
    if (!el) return;
    const tid = _ticketDrawerScrollTicketId();
    const snap = (explicitSnap != null)
        ? explicitSnap
        : (tid && Object.prototype.hasOwnProperty.call(_ticketDrawerScrollPos, tid) ? _ticketDrawerScrollPos[tid] : null);
    if (snap == null) return;
    if (tid) _ticketDrawerScrollPos[tid] = (typeof snap === 'object') ? snap : _ticketDrawerScrollSnapshot(el);
    const gen = ++_ticketDrawerScrollRestoreGen;
    ticketState.ticketDrawerScrollRestoring = true;
    const apply = () => {
        if (gen !== _ticketDrawerScrollRestoreGen) return;
        _applyTicketDrawerScroll(el, snap);
    };
    apply();
    requestAnimationFrame(() => {
        apply();
        requestAnimationFrame(() => {
            apply();
            if (gen === _ticketDrawerScrollRestoreGen) ticketState.ticketDrawerScrollRestoring = false;
        });
    });
    clearTimeout(_ticketDrawerScrollRestoreTimer);
    _ticketDrawerScrollRestoreTimer = setTimeout(() => {
        if (gen !== _ticketDrawerScrollRestoreGen) return;
        ticketState.ticketDrawerScrollRestoring = true;
        apply();
        requestAnimationFrame(() => {
            if (gen === _ticketDrawerScrollRestoreGen) ticketState.ticketDrawerScrollRestoring = false;
        });
    }, 80);
}

function _bindTicketDrawerScrollPersist() {
    const el = _ticketDrawerScrollEl();
    if (!el || el.dataset.scrollPersist === '1') return;
    el.dataset.scrollPersist = '1';
    el.addEventListener('scroll', () => {
        if (ticketState.ticketDrawerScrollRestoring) return;
        const tid = _ticketDrawerScrollTicketId();
        if (tid) _ticketDrawerScrollPos[tid] = _ticketDrawerScrollSnapshot(el);
    }, { passive: true });
}

function toggleTicketFullscreen() {
    _bindTicketDrawerScrollPersist();
    const saved = _saveTicketDrawerScroll();
    ticketState.ticketFullscreen = !ticketState.ticketFullscreen;
    const btn = document.getElementById('drawerFullscreenBtn');
    const drawer = document.getElementById('ticketDrawer');

    if (ticketState.ticketFullscreen) {
        if (typeof chatState.chatFullscreen !== 'undefined' && chatState.chatFullscreen) {
            toggleChatFullscreen();
        }
        if (drawer && drawer.parentElement !== document.body) {
            document.body.appendChild(drawer);
        }
        if (drawer) drawer.classList.add('active');
        const closeBtn = document.getElementById('drawerCloseBtn');
        if (closeBtn) closeBtn.style.display = '';

        document.body.classList.add('ticket-fullscreen');
        if (btn) { btn.textContent = '⊡'; btn.title = '退出全屏'; }
        try {
            if (typeof adsShell !== 'undefined' && adsShell.isProjectShell()) {
                adsShell.closeRight({ persist: false });
            }
        } catch {}
        _restoreTicketDrawerScroll(saved);
    } else {
        document.body.classList.remove('ticket-fullscreen');
        if (btn) { btn.textContent = '⛶'; btn.title = '全屏'; }
        try {
            document.querySelector('.top-bar')?.style.removeProperty('display');
            const mb = document.getElementById('metricsBar');
            if (mb) {
                mb.style.removeProperty('top');
                mb.style.removeProperty('z-index');
            }
        } catch {}

        if (typeof adsShell !== 'undefined' && adsShell.isProjectShell() && projectState.currentProjectId) {
            try { adsShell.remountTicketToWorkbench(); } catch {}
            try { adsShell.openRight({ tab: 'ticket', ticketId: ticketState.currentTimelineTicketId || undefined }); } catch {}
            _restoreTicketDrawerScroll(saved);
            return;
        }
        _restoreTicketDrawerScroll(saved);
    }
}

/**
 * 清空工单抽屉 DOM / 上下文。切项目时必须调用，否则右栏会继续展示上一个项目的工单。
 */
function _clearTicketDrawerContent() {
    try { _stopTicketActionProgress(); } catch {}
    ticketState.currentTimelineTicketId = null;
    window._currentDrawerTicketStatus = '';
    window._currentDrawerTicket = null;
    ticketState.lastTimelineItems = null;
    ticketState.lastStageGroups = [];
    const title = document.getElementById('drawerTitle');
    if (title) title.textContent = '工单详情';
    const pill = document.getElementById('drawerStatusPill');
    if (pill) {
        pill.className = 'drawer-status-pill';
        pill.innerHTML = '';
        pill.dataset.targetLogId = '';
    }
    const body = document.getElementById('drawerBody');
    if (body) {
        body.innerHTML = '<div class="drawer-empty" style="padding:24px;color:var(--text-muted);font-size:13px;">选择工单查看详情</div>';
    }
}

/**
 * @param {{ clear?: boolean, persistRight?: boolean }} [opts]
 *   clear=true 清空抽屉内容（切项目用）；persistRight 传给壳层 closeRight
 */
function closeDrawer(opts = {}) {
    const clear = opts.clear === true;
    if (typeof ticketState.ticketFullscreen !== 'undefined' && ticketState.ticketFullscreen) {
        toggleTicketFullscreen();
    }
    if (typeof adsShell !== 'undefined' && adsShell.isProjectShell()) {
        // 壳层：关工作台（主区 Grid 回弹，无 padding/margin 残留）
        adsShell.closeRight({ persist: opts.persistRight !== false });
        if (clear) _clearTicketDrawerContent();
        else _stopTicketActionProgress();
        return;
    }
    document.getElementById('drawerOverlay')?.classList.remove('active');
    document.getElementById('ticketDrawer')?.classList.remove('active');
    // Dock 占位必须清干净（含拖拽写入的内联 padding），否则主内容区会留出空白
    _clearDockedDrawerReserve();
    if (clear) _clearTicketDrawerContent();
    else _stopTicketActionProgress();
}

/** 清除 Dock 抽屉给主内容区预留的右边距（class / CSS 变量 / 内联 style） */
function _clearDockedDrawerReserve() {
    document.body.classList.remove('has-docked-drawer');
    document.body.style.removeProperty('--docked-drawer-width');
    const main = document.querySelector('.main-container');
    if (main) main.style.paddingRight = '';
}

/** 仅在抽屉打开且为 Dock 时预留主区宽度 */
function _applyDockedDrawerReserve() {
    const drawer = document.getElementById('ticketDrawer');
    if (!drawer?.classList.contains('docked') || !drawer.classList.contains('active')) {
        _clearDockedDrawerReserve();
        return;
    }
    document.body.classList.add('has-docked-drawer');
    const w = drawer.offsetWidth || 500;
    document.body.style.setProperty('--docked-drawer-width', w + 'px');
    // 只用 CSS 变量驱动 padding，避免内联 style 在关闭后残留
    const main = document.querySelector('.main-container');
    if (main) main.style.paddingRight = '';
}

// ==================== v0.19.x 工单「📍 当前进度」区 ====================

   // {ticketId, tickerInterval, startedAt, lastLogAt, currentAction}

function _timelineItemDetail(it) {
    if (!it) return {};
    if (it._detail && typeof it._detail === 'object') return it._detail;
    try { return JSON.parse(it.detail || '{}'); } catch { return {}; }
}

function _liveStreamIsWaiting(text) {
    const t = String(text || '').replace(/\s+/g, ' ').trim();
    if (!t) return true;
    const stripped = t
        .replace(/──\s*实时思考流[^─]*──/g, ' ')
        .replace(/──\s*⏳?\s*调用模型[^─]*──/g, ' ')
        .replace(/调用模型\s*\([^)]*\)/g, ' ')
        .replace(/[─–—⏳🔄]/g, ' ')
        .replace(/\s+/g, ' ')
        .trim();
    return stripped.length < 8;
}

function _waitingForModelHint(startedAt) {
    let elapsed = '';
    try {
        if (startedAt) {
            const sec = Math.max(0, Math.floor((Date.now() - new Date(startedAt).getTime()) / 1000));
            elapsed = sec >= 60 ? `${Math.floor(sec / 60)} 分 ${sec % 60} 秒` : `${sec} 秒`;
        }
    } catch {}
    return [
        '⏳ 正在等模型首包。',
        elapsed ? `已经等了 ${elapsed}。` : '',
        '现在只有「调用模型」占位，还没有思考正文。',
        '若超过一两分钟还不变，通常不是在安静生成，而是同一张工单被反复重新派单。',
    ].filter(Boolean).join('\n');
}

function _ticketLiveStreamTail(ticketId, maxLen = 180) {
    const buf = (window._TICKET_LIVE_STREAM_BUF || {})[ticketId] || '';
    const text = String(buf).replace(/\s+/g, ' ').trim();
    if (!text) return '';
    return text.length > maxLen ? '…' + text.slice(-maxLen) : text;
}

function _ticketLiveSummary() {
    const items = ticketState.lastTimelineItems || [];
    const logs = items.filter(i => i && i._type !== 'comment');
    const running = [...logs].reverse().find(i => i._running);
    const lastStep = [...logs].reverse().find(i =>
        i.action === 'skill_step_start' || i.action === 'skill_step_done');
    const lastLlm = [...logs].reverse().find(i => i.action === 'llm_call');
    const lastThought = [...logs].reverse().find(i => i.action === 'thought_start');
    const src = running || lastStep || lastLlm || lastThought;
    const d = _timelineItemDetail(src);
    const action = d.step_name || d.message || (src && src.action) || '';
    const live = (src && src._live_stream) || d.output_summary || d.message || '';
    const st = window._currentDrawerTicketStatus || '';
    return {
        agent: (src && src.agent_type) || '',
        action: String(action).replace(/\s+/g, ' ').trim().slice(0, 80),
        live: String(live).replace(/\s+/g, ' ').trim().slice(-200),
        logId: (src && src.id) || '',
        running: Boolean(running),
        waiting: /_ready$/.test(st),
        status: st,
    };
}

function _syncTicketLiveBarFromTimeline() {
    const el = document.getElementById('ticketActionProgress');
    const st = ticketState.ticketProgressState;
    if (!el || !st) return;
    const live = _ticketLiveSummary();
    const stream = _ticketLiveStreamTail(st.ticketId);
    const nameEl = el.querySelector('.progress-action-name');
    const logEl = el.querySelector('.progress-latest-log');
    const titleEl = el.querySelector('.progress-title');
    if (['blocked', 'cancelled', 'completed', 'done', 'deployed'].includes(window._currentDrawerTicketStatus || '')) {
        el.style.display = 'none';
        return;
    }
    const curName = (nameEl && nameEl.textContent || '').trim();
    if (live.waiting) {
        if (titleEl) titleEl.textContent = '等待确认';
        if (nameEl) nameEl.textContent = getStatusLabel(live.status) || live.status || '待确认';
        if (logEl && !stream) logEl.textContent = '人审节点，确认后才会继续跑。';
        _renderProgressHealth(el, 'silent');
        _updateProgressActionHint(el, live.action || live.status, 'silent', { waiting: true });
        el.style.display = '';
        return;
    }
    if (titleEl) titleEl.textContent = live.running ? '正在干什么' : '当前进度';
    if (nameEl && live.action && (
        !curName || curName === '—' || curName === '加载中…' || curName === '处理中…'
    )) {
        nameEl.textContent = live.agent ? `${live.agent} · ${live.action}` : live.action;
    }
    if (logEl && (stream || live.live)) {
        logEl.textContent = stream || live.live;
    }
    if (live.running) _renderProgressHealth(el, 'active');
    if (live.running || live.action || stream) el.style.display = '';
}

async function openTicketLiveTask(ticketId) {
    ticketId = ticketId || ticketState.currentTimelineTicketId;
    if (!ticketId) return;
    const live = _ticketLiveSummary();
    if (live.logId) {
        await openTaskFromLog(ticketId, live.logId);
        return;
    }
    await _openTicketTasksPanel(ticketId);
}

function openTicketLiveChat() {
    const tid = ticketState.currentTimelineTicketId;
    if (!tid) return;
    const items = ticketState.lastTimelineItems || [];
    const withChat = [...items].reverse().find(i => i && i._chat_anchor);
    if (withChat) {
        openChatFromLog(tid, withChat._chat_anchor);
        return;
    }
    if (typeof selectTicketForChat === 'function') selectTicketForChat(tid, '');
}

const _PROGRESS_HEALTH_MAP = {
    active:   { icon: '🟢', label: '运行中',   color: 'var(--success)' },
    silent:   { icon: '🟡', label: '静默中',   color: 'var(--warning)' },
    zombie:   { icon: '🔴', label: '疑似挂起', color: 'var(--danger, var(--ads-c-ea4a5a))' },
    starting: { icon: '⚪', label: '刚启动',   color: 'var(--text-muted)' },
};

async function _startTicketActionProgress(ticketId) {
    _stopTicketActionProgress();   // 清旧态
    if (!ticketId || !projectState.currentProjectId) return;
    ticketState.ticketProgressState = {
        ticketId,
        tickerInterval: null,
        startedAt: null,
        lastLogAt: null,
        currentAction: null,
    };
    await _refreshTicketActionProgress();
    if (!ticketState.ticketProgressState || ticketState.ticketProgressState.ticketId !== ticketId) return;
    ticketState.ticketProgressState.tickerInterval = setInterval(() => {
        _tickTicketActionProgress();
    }, 5000);
}

function _stopTicketActionProgress() {
    if (ticketState.ticketProgressState?.tickerInterval) {
        clearInterval(ticketState.ticketProgressState.tickerInterval);
    }
    ticketState.ticketProgressState = null;
}

/** 从后端拉一次完整数据；之后靠 SSE 事件增量刷 latest_log */
async function _refreshTicketActionProgress() {
    const st = ticketState.ticketProgressState;
    if (!st) return;
    const el = document.getElementById('ticketActionProgress');
    if (!el || el.dataset.ticketId !== st.ticketId) return;
    try {
        if (['blocked', 'cancelled', 'completed', 'done', 'deployed'].includes(window._currentDrawerTicketStatus || '')) {
            el.style.display = 'none';
            return;
        }
        const data = await api(`/projects/${projectState.currentProjectId}/tickets/${st.ticketId}/current-action`);
        const live = _ticketLiveSummary();
        const stream = _ticketLiveStreamTail(st.ticketId);
        const actionName = data.current_action || live.action || '';
        const latest = stream || data.latest_log || live.live || '';
        const noPct = el.querySelector('.progress-no-percent');
        if (noPct) {
            noPct.style.display = /compile|uat|unreal|ubt/i.test(actionName) ? '' : 'none';
        }
        if (!actionName && !latest && !live.running && !live.waiting) {
            const idleSt = window._currentDrawerTicketStatus || '';
            if (['cancelled', 'completed', 'done', 'deployed'].includes(idleSt)) {
                el.style.display = 'none';
                st.currentAction = null;
                return;
            }
        }
        st.currentAction = actionName || st.currentAction;
        st.startedAt = data.started_at || st.startedAt;
        if (data.latest_log_at) {
            const incoming = Date.parse(data.latest_log_at);
            const prev = st.lastLogAt ? Date.parse(st.lastLogAt) : 0;
            if (!prev || incoming >= prev) st.lastLogAt = data.latest_log_at;
        }

        el.style.display = '';
        const nameEl = el.querySelector('.progress-action-name');
        if (nameEl) {
            nameEl.textContent = live.agent && actionName && !actionName.includes(live.agent)
                ? `${live.agent} · ${actionName}`
                : (actionName || live.action || getStatusLabel(window._currentDrawerTicketStatus) || '处理中');
        }
        let elapsedMs = data.elapsed_ms;
        let silenceMs = data.silence_ms;
        let trustBackendHealth = true;
        if (elapsedMs == null || elapsedMs < 0) {
            elapsedMs = st.startedAt ? (Date.now() - new Date(st.startedAt).getTime()) : null;
            trustBackendHealth = false;
        }
        if (silenceMs == null || silenceMs < 0) {
            silenceMs = st.lastLogAt ? (Date.now() - new Date(st.lastLogAt).getTime()) : null;
            trustBackendHealth = false;
        }
        const health = live.waiting
            ? 'silent'
            : (trustBackendHealth && data.health
                ? data.health
                : _deriveHealthClient(elapsedMs, silenceMs, st.lastLogAt));
        _renderProgressHealth(el, health);
        _renderProgressElapsed(el, elapsedMs, silenceMs);
        const logEl = el.querySelector('.progress-latest-log');
        if (logEl) {
            const controls = createRenderActions();
            controls.mount(logEl, _linkifyErrors(controls, latest || (live.waiting ? '人审节点，确认后才会继续跑。' : '处理中…')));
        }
        _updateProgressActionHint(el, actionName, health, { waiting: live.waiting, silenceMs });
        if (live.waiting) {
            const titleEl = el.querySelector('.progress-title');
            if (titleEl) titleEl.textContent = '等待确认';
        }
    } catch (e) {
        console.warn('[progress] refresh failed:', e);
    }
}

/** 5s ticker：仅用本地 startedAt / lastLogAt 重算 elapsed / silence */
function _tickTicketActionProgress() {
    const st = ticketState.ticketProgressState;
    const el = document.getElementById('ticketActionProgress');
    if (!st || !el || !st.currentAction) return;

    const now = Date.now();
    let elapsedMs = null;
    let silenceMs = null;
    if (st.startedAt) {
        try { elapsedMs = now - new Date(st.startedAt).getTime(); } catch {}
    }
    if (st.lastLogAt) {
        try { silenceMs = now - new Date(st.lastLogAt).getTime(); } catch {}
    }
    _renderProgressElapsed(el, elapsedMs, silenceMs);

    // 活性状态随时间推进也要更新（60s/300s 阈值）
    const waiting = /_ready$/.test(window._currentDrawerTicketStatus || '');
    const health = waiting ? 'silent' : _deriveHealthClient(elapsedMs, silenceMs, st.lastLogAt);
    _renderProgressHealth(el, health);
    _updateProgressActionHint(el, st.currentAction, health, { waiting, silenceMs });
    const buf = (window._TICKET_LIVE_STREAM_BUF || {})[st.ticketId];
    if (buf && typeof _applyTicketLiveStreamToTasks === 'function') {
        _applyTicketLiveStreamToTasks(st.ticketId, buf);
    }

    // 每分钟强制重拉一次（兜底 SSE 丢包）
    if (elapsedMs != null && Math.floor(elapsedMs / 60000) !== Math.floor((elapsedMs - 5000) / 60000)) {
        _refreshTicketActionProgress();
    }
}

function _deriveHealthClient(elapsedMs, silenceMs, lastLogAt) {
    if (!lastLogAt) {
        if (elapsedMs == null || elapsedMs < 60_000) return 'starting';
        if (elapsedMs < 300_000) return 'silent';
        return 'zombie';
    }
    if (silenceMs == null) return 'active';
    if (silenceMs < 60_000) return 'active';
    if (silenceMs < 300_000) return 'silent';
    return 'zombie';
}

function _renderProgressHealth(el, health) {
    const badge = el.querySelector('.progress-health-badge');
    if (!badge) return;
    const info = _PROGRESS_HEALTH_MAP[health] || _PROGRESS_HEALTH_MAP.starting;
    badge.textContent = `${info.icon} ${info.label}`;
    badge.style.color = info.color;

    // 呼吸动画：silent/starting 状态说明进程存活但无输出，加动画增加感知
    badge.classList.toggle('progress-badge-pulse', health === 'silent' || health === 'starting');
}

// 动作感知提示：长时间无输出的动作给出上下文说明
const _ACTION_HINTS = {
    run_engine_compile: 'UBT 全量编译中，C++ 通常要 3-10 分钟，过程中可能长时间没新日志。',
    run_engine_compile_check: 'UBT 增量编译检查中，通常 1-3 分钟。',
    run_h5_typecheck: '正在对 Phaser 仓库跑 tsc --noEmit…',
    run_h5_playtest: '正在 build 并打开 H5 产物检查运行时错误…',
    run_uat: 'RunUAT 打包中，根据项目大小需要 5-20 分钟。',
    playtest: 'Play-In-Editor 测试运行中，等待测试结果…',
    write_prd: '正在写需求/简报。完整 CLI 输出在「后台任务」里。',
    skill_director_brief: '正在整理视频简报。工具流水已折叠，点「后台任务」看实时输出。',
    skill_director_visual: '正在锁定人物与音色。完整思考/工具日志在「后台任务」里追加。',
    skill_director_script: '正在写分镜脚本。完整输出在「后台任务」里。',
};

function _humanActionHint(actionName, health, extra) {
    extra = extra || {};
    if ((window._currentDrawerTicketStatus || '') === 'blocked') {
        return '已阻塞。原因在工单最上面的说明卡：CLI/预算到点被掐断，上一阶段产物还在。点「解除 blocked」从当前阶段重跑。';
    }
    if (extra.waiting || /_ready$/.test(window._currentDrawerTicketStatus || '')) {
        return '人审节点：确认当前产物后才会继续。确认卡在工单最上面。';
    }
    const key = Object.keys(_ACTION_HINTS).find(k => (actionName || '').includes(k));
    const base = key
        ? _ACTION_HINTS[key]
        : 'Agent 正在执行。完整 CLI 输出在「后台任务」里。';
    const silenceMs = extra.silenceMs;
    if (health === 'zombie' || (typeof silenceMs === 'number' && silenceMs >= 300_000)) {
        const ago = typeof silenceMs === 'number' ? _fmtDurationShort(silenceMs) : '较长时间';
        return `已经 ${ago} 没有新输出。${base} 若一直不动，打开后台任务看完整日志，或停止后重跑。`;
    }
    if (health === 'silent' || health === 'starting') {
        const ago = typeof silenceMs === 'number' && silenceMs >= 10_000
            ? `已经 ${_fmtDurationShort(silenceMs)} 没新字。`
            : '正在等模型首包或下一轮工具。';
        return `${ago} ${base}`;
    }
    return base;
}

function _updateProgressActionHint(el, actionName, health, extra) {
    const hintEl = el.querySelector('.progress-action-hint');
    if (!hintEl) return;
    const text = _humanActionHint(actionName, health, extra);
    if (!text) {
        hintEl.style.display = 'none';
        return;
    }
    hintEl.textContent = text;
    hintEl.style.display = '';
    hintEl.classList.toggle('is-zombie', health === 'zombie');
    hintEl.classList.toggle('is-info', health === 'active');
}

function _renderProgressElapsed(el, elapsedMs, silenceMs) {
    const elapsedEl = el.querySelector('.progress-elapsed');
    const silenceEl = el.querySelector('.progress-silence');
    if (elapsedEl) {
        elapsedEl.textContent = elapsedMs != null ? `⏱ 已用时 ${_fmtDurationShort(elapsedMs)}` : '';
    }
    if (silenceEl) {
        if (silenceMs == null) {
            silenceEl.textContent = '';
        } else if (silenceMs < 10_000) {
            silenceEl.textContent = '🔄 刚刚有输出';
        } else {
            silenceEl.textContent = `· ${_fmtDurationShort(silenceMs)}前有输出`;
        }
    }
}

function _fmtDurationShort(ms) {
    if (ms == null) return '-';
    const sec = Math.max(0, Math.floor(ms / 1000));
    if (sec < 60) return `${sec}s`;
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    if (m < 60) return `${m}m ${s}s`;
    const h = Math.floor(m / 60);
    return `${h}h ${m % 60}m`;
}

/** 跳到操作日志面板（点击"查看操作日志 →"） */
function scrollToLogPanel() {
    const logPanel = document.getElementById('logPanel') || document.getElementById('logTimeline');
    if (logPanel) {
        logPanel.scrollIntoView({behavior: 'smooth', block: 'center'});
        logPanel.classList.add('flash-highlight');
        setTimeout(() => logPanel.classList.remove('flash-highlight'), 1500);
    }
}

/** 统一的按钮状态同步（图标 + title + active class + body class） */
function _syncDockBtnState(isDocked) {
    const btn = document.getElementById('drawerDockBtn');
    if (!btn) return;
    btn.classList.toggle('active', isDocked);
    if (isDocked) {
        btn.innerHTML = '📍';  // Dock 态 = 实心定位
        btn.title = 'Dock 模式开启（与主内容并排）。点击切回浮动';
    } else {
        btn.innerHTML = '📌';  // 浮动态 = 图钉
        btn.title = '浮动模式（遮盖主内容）。点击切 Dock 模式';
    }
    // 占位只跟「抽屉打开且 Dock」绑定；关抽屉/切浮动时立即回弹主区
    _applyDockedDrawerReserve();
}

/** 切换抽屉的 浮动/固定(Dock) 模式。状态保存到 localStorage */
function toggleDrawerDock() {
    const drawer = document.getElementById('ticketDrawer');
    const isDocked = drawer.classList.toggle('docked');
    _syncDockBtnState(isDocked);
    try {
        localStorage.setItem('drawer_dock_mode', isDocked ? '1' : '0');
    } catch {}
}

/** 初始化抽屉宽度拖拽 */
function _initDrawerResize() {
    const handle = document.getElementById('drawerResizeHandle');
    const drawer = document.getElementById('ticketDrawer');
    if (!handle || !drawer) return;

    let startX = 0;
    let startWidth = 0;

    handle.addEventListener('mousedown', (e) => {
        e.preventDefault();
        startX = e.clientX;
        startWidth = drawer.offsetWidth;
        handle.classList.add('dragging');
        document.body.style.cursor = 'col-resize';
        document.body.style.userSelect = 'none';

        const onMove = (e) => {
            // 向左拖 → 变宽，向右拖 → 变窄
            const delta = startX - e.clientX;
            const newWidth = Math.min(900, Math.max(320, startWidth + delta));
            drawer.style.width = newWidth + 'px';
            // docked 且打开时只更新 CSS 变量（由 body.has-docked-drawer 驱动 padding）
            if (drawer.classList.contains('docked') && drawer.classList.contains('active')) {
                document.body.style.setProperty('--docked-drawer-width', newWidth + 'px');
            }
        };

        const onUp = () => {
            handle.classList.remove('dragging');
            document.body.style.cursor = '';
            document.body.style.userSelect = '';
            document.removeEventListener('mousemove', onMove);
            document.removeEventListener('mouseup', onUp);
            // 保存宽度到 localStorage
            try {
                localStorage.setItem('drawer_width', drawer.offsetWidth);
            } catch {}
        };

        document.addEventListener('mousemove', onMove);
        document.addEventListener('mouseup', onUp);
    });

    // 恢复上次宽度
    try {
        const saved = parseInt(localStorage.getItem('drawer_width'));
        if (saved >= 320 && saved <= 900) {
            drawer.style.width = saved + 'px';
            // 同步 CSS 变量，确保 docked 时 padding-right 正确
            document.body.style.setProperty('--docked-drawer-width', saved + 'px');
        }
    } catch {}
}

// 页面加载后初始化拖拽；顺带清掉历史残留的内联 padding（关抽屉后主区留白 bug）


/** 打开抽屉时根据用户偏好自动应用 Dock 状态 */
function _applyDrawerDockPreference() {
    let pref = '0';
    try {
        pref = localStorage.getItem('drawer_dock_mode') || '0';
    } catch {}
    const drawer = document.getElementById('ticketDrawer');
    const isDocked = pref === '1';
    drawer.classList.toggle('docked', isDocked);
    _syncDockBtnState(isDocked);
}

/** 加载前置依赖工单详情 */
async function _loadDependencyDetails(depIds) {
    const controls = createRenderActions();
    const container = document.getElementById('drawerDepsList');
    if (!container || !projectState.currentProjectId) return;

    let html = '';
    for (const depId of depIds) {
        try {
            const dep = await api(`/projects/${projectState.currentProjectId}/tickets/${depId}`);
            const shortId = (dep.id || '').slice(-6);
            const statusColor = getStatusColor(dep.status);
            const statusLabel = dep.status_label || getStatusLabel(dep.status);
            const isComplete = dep.status === 'deployed';
            html += `
            <div class="subtask-item child-ticket-link ${isComplete ? 'completed' : ''}"
                 ${controls.click(event => { event.stopPropagation(); openTicketDrawer(dep.id); })}
                 title="点击查看依赖工单详情">
                <span class="subtask-icon">${isComplete ? '✅' : '⏳'}</span>
                <span class="tl-id-badge" style="font-size:11px; margin-right:4px;">#${shortId}</span>
                <span class="subtask-title" style="flex:1;">${escHtml(dep.title)}</span>
                <span class="tl-status-badge" style="font-size:11px; border-left:2px solid ${statusColor}; padding:1px 6px;">${escHtml(statusLabel)}</span>
            </div>`;
        } catch (e) {
            html += `<div class="subtask-item"><span class="subtask-icon">❓</span><span class="subtask-title">${depId} (加载失败)</span></div>`;
        }
    }
    controls.mount(container, html);
}

/** 加载后续依赖工单（依赖此工单的工单） */
async function _loadDependents(ticketId, projectId) {
    const controls = createRenderActions();
    const section = document.getElementById('drawerDependentsSection');
    if (!section || !projectId) return;

    try {
        const data = await api(`/projects/${projectId}/ticket-graph`);
        const dependents = (data.edges || [])
            .filter(e => e.type === 'dependency' && e.source === ticketId)
            .map(e => e.target);

        if (dependents.length === 0) return;

        let html = `<div class="drawer-section"><h4>🔗 后续工单 (${dependents.length})</h4><div class="subtask-list">`;
        for (const depId of dependents) {
            const node = (data.nodes || []).find(n => n.id === depId);
            if (!node) continue;
            const shortId = (node.id || '').slice(-6);
            const statusColor = getStatusColor(node.status);
            html += `
            <div class="subtask-item child-ticket-link"
                 ${controls.click(event => { event.stopPropagation(); openTicketDrawer(node.id); })}>
                <span class="subtask-icon">➡️</span>
                <span class="tl-id-badge" style="font-size:11px; margin-right:4px;">#${shortId}</span>
                <span class="subtask-title" style="flex:1;">${escHtml(node.title)}</span>
                <span class="tl-status-badge" style="font-size:11px; border-left:2px solid ${statusColor}; padding:1px 6px;">${escHtml(node.status_label || '')}</span>
            </div>`;
        }
        html += '</div></div>';
        controls.mount(section, html);
    } catch (e) { /* ignore */ }
}

export function initTicketArtifacts() {
    document.addEventListener('DOMContentLoaded', () => {
        _initDrawerResize();
        const drawer = document.getElementById('ticketDrawer');
        if (!drawer?.classList.contains('active')) {
            _clearDockedDrawerReserve();
        }
    });
}

export {
    _applyDockedDrawerReserve,
    _applyDrawerDockPreference,
    _bindTicketDrawerScrollPersist,
    _clearDockedDrawerReserve,
    _clearTicketDrawerContent,
    _deriveHealthClient,
    _fmtDurationShort,
    _icebreakLaunchCards,
    _liveStreamIsWaiting,
    _loadDependencyDetails,
    _loadDependents,
    _renderProgressElapsed,
    _renderProgressHealth,
    _restoreTicketDrawerScroll,
    _saveTicketDrawerScroll,
    _showUEScreenshotsInChat,
    _startTicketActionProgress,
    _stopTicketActionProgress,
    _syncTicketLiveBarFromTimeline,
    _ticketDrawerScrollEl,
    _ticketDrawerScrollPos,
    _ticketDrawerScrollSnapshot,
    _ticketDrawerScrollTicketId,
    _updateProgressActionHint,
    _waitingForModelHint,
    cancelTicket,
    closeDrawer,
    onVideoGenerated,
    openTicketLiveChat,
    openTicketLiveTask,
    patchActionState,
    pickIcebreakOption,
    refreshIcebreakEnvStatus,
    renderActionStateSummary,
    renderCIBuildDiagnosisCard,
    renderGenerateImageCard,
    renderGenerateVideoCard,
    renderIcebreakCard,
    renderUEFrameworkCard,
    reworkTicket,
    runAutoNextAfterProjectCreated,
    startTicket,
    toggleCollapsible,
    toggleDrawerDock,
    toggleTicketFullscreen,
};
