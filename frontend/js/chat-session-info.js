import { requestRaw } from './api.js';
import { escapeHtml } from './dom/text.js';
import { chatState, projectState } from './state.js';

const byId = id => document.getElementById(id);
const exact = new Intl.NumberFormat('zh-CN');
const compact = new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 });
const count = n => Number.isFinite(n) ? exact.format(n) : '未记录';
const scope = () => JSON.stringify([projectState.currentProjectId, projectState.currentChatSessionId]);
let displayedScope = null;
let activeRequest = null;

function rows(fields) {
    return '<dl class="chat-info-rows">' + fields.map(([name, value]) =>
        `<dt>${escapeHtml(name)}</dt><dd>${escapeHtml(value)}</dd>`).join('') + '</dl>';
}

function usageCard(label, usage) {
    const input = usage?.input_tokens;
    const output = usage?.output_tokens;
    const total = Number.isFinite(input) || Number.isFinite(output) ? (input ?? 0) + (output ?? 0) : null;
    const labelTotal = total === null ? '未记录' : compact.format(total);
    return `<div class="chat-info-card"><span>${label}</span><strong title="${count(total)}">${labelTotal}</strong>
        <small>${count(usage?.calls)} 次模型调用</small></div>`;
}

function renderTokens(usage) {
    const s = usage?.session;
    const outputs = usage?.recent_outputs ?? [];
    const peak = Math.max(1, ...outputs);
    const chart = outputs.length ? `<div class="chat-info-chart" role="img" aria-label="最近 ${outputs.length} 次已记录调用的输出 Token">
        ${outputs.map(n => `<i title="${count(n)}" style="--bar-size:${Math.max(0, Math.min(100, n / peak * 100))}%"></i>`).join('')}</div>` : '';
    return `<div class="chat-info-usage">${usageCard('最近一轮', usage?.turn)}${usageCard('本次会话', s)}</div>${chart}` +
        rows([['累计输入', count(s?.input_tokens)], ['累计输出', count(s?.output_tokens)],
            ['估算费用', s?.estimated_cost_usd != null ? `USD ${s.estimated_cost_usd.toFixed(6)}` : '未记录']]) +
        '<p class="chat-info-note">只汇总有归属的用量记录；不包含未上报的 Token 和缓存命中率。</p>';
}

function renderMedia(media) {
    const kinds = { image: '图片', video: '视频', audio: '音频', '3d': '3D' };
    const statuses = { waiting: '等待中', queued: '排队中', running: '生成中', done: '已完成', failed: '失败', cancelled: '已取消' };
    byId('chatInfoMediaCount').textContent = media.length === 12 ? '最近 12 项' : `${media.length} 项`;
    if (!media.length) return '<p class="chat-info-note">本会话还没有已关联的生成任务。</p>';
    return '<ul class="chat-info-media">' + media.map(task => {
        const kind = Object.hasOwn(kinds, task.kind) ? kinds[task.kind] : '生成任务';
        const status = Object.hasOwn(statuses, task.status) ? statuses[task.status] : '未知状态';
        const name = [kind, task.engine || task.provider].filter(Boolean).join(' · ');
        return `<li data-status="${escapeHtml(task.status)}"><span title="${escapeHtml(task.id)}">${escapeHtml(name)}</span><span>${status}</span></li>`;
    }).join('') + '</ul>';
}

function renderInfo(info) {
    const project = !!projectState.currentProjectId;
    byId('chatInfoScope').textContent = project ? '项目会话' : '全局会话';
    byId('chatInfoEnvironment').innerHTML = rows([
        ['会话', info.title || '新对话'],
        ['目录', info.directory || (project ? '未配置项目目录' : '未绑定项目目录')],
        ['最近模型', [info.model, info.transport].filter(Boolean).join(' · ') || '尚无调用记录'],
    ]);
    byId('chatInfoMedia').innerHTML = renderMedia(info.media ?? []);
    byId('chatInfoContext').innerHTML = rows([
        ['对话消息', count(info.context?.messages)], ['已记录轮次', count(info.context?.turns)],
        ['最近输入', Number.isFinite(info.context?.last_input_tokens) ? `${count(info.context.last_input_tokens)} tokens` : '未记录'],
    ]) + '<p class="chat-info-note">最近输入取自模型调用记录；模型窗口上限未记录，无法计算占用比例。</p>';
    byId('chatInfoTokens').innerHTML = renderTokens(info.usage);
}

export async function syncChatSessionInfo(force = false) {
    const panel = byId('chatSessionInfo');
    const toggle = byId('chatSessionInfoBtn');
    if (!panel || !toggle) return;
    toggle.hidden = chatState.chatMode !== 'global';
    if (toggle.hidden) closeChatSessionInfo();
    if (panel.hidden) return;
    byId('chatPanel')?.classList.toggle('chat-info-project', !!projectState.currentProjectId);

    const nextScope = scope();
    if (!force && nextScope === displayedScope) return;
    const changed = nextScope !== displayedScope;
    displayedScope = nextScope;
    activeRequest?.abort();
    activeRequest = null;
    const status = byId('chatSessionInfoStatus');
    const sections = byId('chatSessionInfoSections');
    if (changed) {
        sections.hidden = true;
        panel.querySelector('.chat-info-scroll').scrollTop = 0;
    }
    const [project, session] = JSON.parse(nextScope);
    if (!session) {
        status.textContent = '当前还没有会话。发送一条消息或打开历史会话后即可查看。';
        return;
    }
    status.textContent = changed || sections.hidden ? '正在读取会话信息…' : '';
    const request = new AbortController();
    activeRequest = request;
    const base = project ? `/api/projects/${encodeURIComponent(project)}/chat` : '/api/chat';
    const isCurrent = () => activeRequest === request && scope() === nextScope && !panel.hidden;
    try {
        const response = await requestRaw(`${base}/sessions/${encodeURIComponent(session)}/info`, { signal: request.signal });
        if (!response.ok) throw new Error('会话信息无法读取');
        const data = await response.json();
        if (!isCurrent()) return;
        if (data.session_id !== session) throw new Error('会话信息不匹配');
        renderInfo(data);
        sections.hidden = false;
        status.textContent = '';
    } catch {
        if (isCurrent()) status.textContent = sections.hidden ? '无法读取会话信息，请点击刷新重试。' : '刷新失败，当前显示上次读取的数据。';
    } finally {
        if (activeRequest === request) activeRequest = null;
    }
}

export function closeChatSessionInfo(restoreFocus = false) {
    const panel = byId('chatSessionInfo');
    if (!panel || panel.hidden) return;
    panel.hidden = true;
    byId('chatPanel')?.classList.remove('chat-info-open', 'chat-info-project');
    const toggle = byId('chatSessionInfoBtn');
    toggle?.setAttribute('aria-expanded', 'false');
    if (restoreFocus && !toggle?.hidden) toggle?.focus();
    activeRequest?.abort();
    activeRequest = null;
    displayedScope = null;
}

export function dismissChatSessionInfo() { closeChatSessionInfo(true); }
export function reloadChatSessionInfo() { return syncChatSessionInfo(true); }

export function toggleChatSessionInfo() {
    const panel = byId('chatSessionInfo');
    if (!panel || chatState.chatMode !== 'global') return;
    if (!panel.hidden) return dismissChatSessionInfo();
    for (const id of ['memoryPanel', 'chatHistoryPanel', 'sessionMaterialsPanel']) {
        const other = byId(id);
        if (other) other.style.display = 'none';
    }
    panel.hidden = false;
    byId('chatPanel')?.classList.add('chat-info-open');
    byId('chatSessionInfoBtn')?.setAttribute('aria-expanded', 'true');
    byId('chatSessionInfoClose')?.focus();
    return syncChatSessionInfo();
}

export function handleChatSessionInfoKey(event) {
    const panel = byId('chatSessionInfo');
    if (event.key !== 'Escape' || !panel || panel.hidden || !panel.getClientRects().length) return;
    event.preventDefault();
    dismissChatSessionInfo();
}
