import { _renderFileChips, _renderTimelineMediaGrid, _renderTimelineTestBar, renderLogItem } from './activity-log.js';
import { getStatusLabel, showToast } from './agents.js';
import { api, originalApi } from './api.js';
import { lightAIConnectionResult } from './lightai-connection.js';
import { _buildConfirmVideoGateCardHtml } from './chat-compose.js';
import {
    _projectTraitsList, formatChatContent, openKnowledgeDocFromChat, openRepoFileFromChat,
    selectTicketForChat,
} from './chat-files.js';
import { toggleChatPanel } from './chat-panel.js';
import { locateInTicketFeed, switchChatSession } from './chat-sessions.js';
import { _TICKET_CMD_REF, _buildTicketTasksFromLogs, _detailTaskId } from './chat-thinking.js';
import { createRenderActions } from './dom/list-controls.js';
import { escHtml, escapeHtml } from './dom/text.js';
import { refreshBoard } from './projects.js';
import { adsShell } from './shell.js';
import { openTicketDrawer } from './ticket-drawer.js';
import { chatState, projectState, ticketState } from './state.js';
import {
    _syncTicketLiveBarFromTimeline, cancelTicket, closeDrawer, openTicketLiveChat,
    openTicketLiveTask, reworkTicket, startTicket,
} from './ticket-artifacts.js';
import { formatTime } from './workspace-files.js';
import { updateSpecTimeline } from './ticket-spec.js';

// ==================== 统一时间轴 + 评论功能 ====================

/** 当前打开的工单 ID（供刷新时间轴使用） */

/** 是否显示二级详细日志（工具流水）。打开工单时强制收起，避免主轴被 react_tool 刷屏。 */


function _timelineItemTier(i) {
    if (!i) return 'secondary';
    if (i._type === 'comment') return 'primary';
    const action = i.action || '';
    if (action === 'react_tool' || action === 'tool_call' || action === 'shell_exec'
        || action === 'command_run' || action.startsWith('chat:')) {
        return 'secondary';
    }
    if (action === 'llm_call' || action === 'thought_start' || action === 'thought_done'
        || i._running) {
        return 'primary';
    }
    return i._tier || 'secondary';
}
/** 最近一次渲染的时间轴原始数据（折叠组懒展开时要回查） */

/** 后端给的 UI 大组声明序（stage_groups），用于阶段树的树干顺序 */

/** 手动展开/收起过的阶段（key → bool）；没记录的按"是否收尾"默认 */
let _stageOpenState = {};

/**
 * 加载并渲染统一时间轴（logs + comments 合并）
 */
async function _loadUnifiedTimeline(ticketId) {
    ticketState.currentTimelineTicketId = ticketId;
    const container = document.getElementById('unifiedTimeline');
    if (!container) return;
    try {
        const data = await api(`/tickets/${ticketId}/timeline`);
        if (!container.isConnected || ticketState.currentTimelineTicketId !== ticketId) return;
        ticketState.lastStageGroups = data.stage_groups || [];
        _renderUnifiedTimeline(container, data.timeline || []);
        updateSpecTimeline(ticketId, data.timeline);
    } catch (e) {
        if (container.isConnected && ticketState.currentTimelineTicketId === ticketId) {
            container.innerHTML = `<div style="color:var(--text-muted);font-size:13px;">加载失败: ${escHtml(e.message)}</div>`;
            updateSpecTimeline(ticketId, null);
        }
    }
}

/**
 * 渲染时间轴列表到指定容器
 */
function _renderUnifiedTimeline(container, items) {
    const controls = createRenderActions();
    if (!container) return;
    ticketState.lastTimelineItems = items;
    if (items.some(i => i && i._running)) {
        const lastLlm = [...items].reverse().find(i => i && i.action === 'llm_call');
        if (lastLlm) lastLlm._running = true;
    }
    // 先把 logId → taskId 索引建好，再渲染 —— 条目上的「📟 后台记录」链接查的就是它。
    // 不能等用户打开后台任务面板才建：那时时间轴早渲染完了，链接一个都不会出现。
    // 建表函数吃 DESC（内部自己 reverse），时间轴是 ASC，所以倒过来喂。
    try { _buildTicketTasksFromLogs([...items].reverse()); } catch (e) { console.warn('任务索引构建失败', e); }
    // 后端标的 _task_ref 收进索引：openTaskFromLog 只拿得到 (ticketId, logId)，
    // 拿不到 item 本身，所以得先把映射落下来。
    try {
        for (const it of items) {
            if (!it || !it.id) continue;
            const tid = it.ticket_id || ticketState.currentTimelineTicketId || '';
            if (!tid) continue;
            const ref = it._task_ref || _detailTaskId(it);
            if (!ref) continue;
            (_TICKET_CMD_REF[tid] = _TICKET_CMD_REF[tid] || {})[it.id] = ref;
        }
    } catch (e) { console.warn('命令记录索引构建失败', e); }

    // 换工单/重新加载时清掉展开状态，否则 id 会错位到别的组
    _expandedTimelineGroups = new Set();
    _stageOpenState = {};
    const primary = items.filter(i => _timelineItemTier(i) === 'primary' || i._type === 'comment');
    const secondary = items.filter(i => _timelineItemTier(i) === 'secondary' && i._type !== 'comment');

    const btn = document.getElementById('secondaryLogsToggle');
    if (btn) {
        btn.textContent = ticketState.showSecondaryLogs
            ? `收起工具流水 (${secondary.length})`
            : `工具流水 (${secondary.length})`;
        btn.style.display = secondary.length ? '' : 'none';
    }

    let html = _renderTimelineStageTree(controls, primary);

    if (secondary.length > 0) {
        html += `
        <div class="secondary-logs-toggle">
            <div id="secondaryLogsContent" style="display:${ticketState.showSecondaryLogs ? '' : 'none'}">
                ${ticketState.showSecondaryLogs ? _renderTimelineGrouped(controls, secondary, 's') : ''}
            </div>
        </div>`;
    }

    if (!html) {
        html = `<div style="color:var(--text-muted);font-size:13px;padding:8px 0;">暂无记录</div>`;
    }

    controls.mount(container, html);
    _syncDrawerStatusPill(items, window._currentDrawerTicketStatus);
    _syncTicketLiveBarFromTimeline();
}

/**
 * 更新工单标题栏后面的状态/步骤胶囊，并记录对应的目标 logId 供点击跳转
 */
function _syncDrawerStatusPill(items, fallbackStatus) {
    const pill = document.getElementById('drawerStatusPill');
    if (!pill) return;

    const logs = Array.isArray(items) ? items.filter(i => i && i._type === 'log') : [];
    const runningLogs = logs.filter(i => i._running);
    // 优先取更细的 skill_step_start，其次 thought_start / tool_start
    const runningStep = runningLogs.find(i => i.action === 'skill_step_start') || runningLogs[runningLogs.length - 1];

    if (runningStep) {
        const d = runningStep._detail || (() => {
            try { return JSON.parse(runningStep.detail || '{}'); } catch { return {}; }
        })();
        const idx = d.step_index && d.step_total ? `[${d.step_index}/${d.step_total}] ` : '';
        const name = d.step_name || d.message || runningStep.action || '处理中';
        const shortName = name.length > 26 ? name.slice(0, 24) + '…' : name;
        pill.className = 'drawer-status-pill is-running';
        pill.dataset.targetLogId = runningStep.id || '';
        pill.innerHTML = `<span class="skill-step-spinner">⟳</span> <span>${escHtml(idx + shortName)} · 进行中</span>`;
        pill.style.display = 'inline-flex';
        return;
    }

    // 没有 running 步骤时，找最后一条关键状态日志（blocked / reject / complete / skill_step_done / skill_step_error）
    const lastKeyLog = [...logs].reverse().find(i =>
        ['blocked', 'reject', 'complete', 'skill_step_error', 'skill_step_done', 'thought_done'].includes(i.action || '')
    ) || logs[logs.length - 1];

    const st = fallbackStatus || (lastKeyLog && lastKeyLog.to_status) || '';
    const stLabel = st ? getStatusLabel(st) : '';
    const isErr = st === 'blocked' || /failed|rejected/i.test(st) || (lastKeyLog && lastKeyLog.level === 'error');
    const isDone = st === 'deployed' || st === 'testing_done' || st === 'done';

    if (lastKeyLog || stLabel) {
        let labelText = stLabel;
        if (lastKeyLog && (lastKeyLog.action === 'skill_step_error' || lastKeyLog.action === 'reject')) {
            const d = lastKeyLog._detail || {};
            const stepName = d.step_name || '';
            if (stepName && stLabel) labelText = `${stLabel} · ${stepName}`;
        }
        if (!labelText && lastKeyLog) {
            const d = lastKeyLog._detail || {};
            labelText = d.step_name || d.message || lastKeyLog.action || '最新记录';
        }
        if (labelText.length > 28) labelText = labelText.slice(0, 26) + '…';
        const stateCls = isErr ? 'is-error' : (isDone ? 'is-done' : 'is-idle');
        const icon = isErr ? '❌' : (isDone ? '✅' : '📍');
        pill.className = `drawer-status-pill ${stateCls}`;
        pill.dataset.targetLogId = (lastKeyLog && lastKeyLog.id) || '';
        pill.innerHTML = `<span>${icon}</span> <span>${escHtml(labelText)}</span>`;
        pill.style.display = 'inline-flex';
    } else {
        pill.style.display = 'none';
    }
}

/**
 * 点击工单标题栏后的状态胶囊 → 展开所属阶段/折叠组/详细日志并滚动高亮该步骤
 */
function scrollDrawerSection(id) {
    const body = document.getElementById('drawerBody');
    if (!body) return;
    if (!id || id === 'top') {
        body.scrollTo({ top: 0, behavior: 'smooth' });
        return;
    }
    if (id === 'timelineSection') {
        jumpToActiveTimelineStep();
        return;
    }
    const el = document.getElementById(id);
    if (!el) {
        if (id === 'drawerSectionArtifacts') {
            showToast('这个工单还没有产出文件', 'info');
        }
        return;
    }
    const nav = document.getElementById('drawerStickyNav');
    const navH = nav ? nav.offsetHeight : 0;
    const bodyRect = body.getBoundingClientRect();
    const elRect = el.getBoundingClientRect();
    const nextTop = body.scrollTop + (elRect.top - bodyRect.top) - navH - 6;
    body.scrollTo({ top: Math.max(0, nextTop), behavior: 'smooth' });
}

function jumpToActiveTimelineStep() {
    const pill = document.getElementById('drawerStatusPill');
    const container = document.getElementById('unifiedTimeline');
    if (!container) return;

    const targetId = pill?.dataset?.targetLogId || '';
    let targetEl = targetId
        ? container.querySelector(`.log-item[data-log-id="${CSS.escape(targetId)}"]`)
        : null;

    // 若目标在尚未懒渲染的收起阶段或循环组里，先定位并展开对应阶段
    if (!targetEl && targetId && Array.isArray(ticketState.lastTimelineItems)) {
        const segs = _timelineStagePool();
        segs.forEach((seg, idx) => {
            if (seg.items.some(i => i && i.id === targetId)) {
                const stageWrap = document.getElementById(`tls-${idx}`);
                if (stageWrap && !stageWrap.classList.contains('open')) {
                    toggleTimelineStage(`tls-${idx}`);
                }
            }
        });
        targetEl = container.querySelector(`.log-item[data-log-id="${CSS.escape(targetId)}"]`);
    }

    const secondary = document.getElementById('secondaryLogsContent');
    const inPrimary = (el) => el && (!secondary || !secondary.contains(el));

    // 兜底：只在主时间轴里找正在跑的条目。以前用 querySelectorAll('.log-item').pop()
    // 会命中隐藏「工具流水」里最后一条 react_tool，再自动展开，工单看起来全是 Tool。
    if (!targetEl || !inPrimary(targetEl)) {
        const primaryItems = [...container.querySelectorAll('.log-item')].filter(inPrimary);
        targetEl = primaryItems.find(el =>
                el.classList.contains('log-item-running')
                || el.classList.contains('step-running'))
            || container.querySelector('.log-skill-step.step-running, .log-item.log-item-running')
            || primaryItems.pop()
            || document.getElementById('timelineSection');
    }
    if (!targetEl) return;
    if (secondary && secondary.contains(targetEl)) {
        targetEl = document.getElementById('timelineSection') || targetEl;
    }

    // 1. 若在收起的阶段节点内，先展开该阶段
    const parentStage = targetEl.closest && targetEl.closest('.timeline-stage');
    if (parentStage && !parentStage.classList.contains('open') && parentStage.id) {
        toggleTimelineStage(parentStage.id);
    }

    // 2. 若在收起的循环折叠组内，先展开该折叠组
    const parentGroup = targetEl.closest && targetEl.closest('.timeline-group');
    if (parentGroup && !parentGroup.classList.contains('expanded') && parentGroup.id) {
        toggleTimelineGroup(parentGroup.id);
    }

    setTimeout(() => {
        targetEl.scrollIntoView({ behavior: 'smooth', block: 'center' });
        if (targetEl.classList && targetEl.classList.contains('log-item')) {
            targetEl.classList.add('timeline-jump-highlight');
            setTimeout(() => targetEl.classList.remove('timeline-jump-highlight'), 1800);
        }
    }, 60);
}

// ==================== 时间轴阶段树（按 SOP 阶段分层） ====================
// 之前是纯平铺：630 条日志一条挨一条，看不出「哪一段是在编译、哪一段在验收」。
// 后端 /timeline 现在给每条日志标了 `_stage` / `_stage_group`（来源是项目 SOP 的
// trigger_on + pipeline_view，不是前端猜的），这里把连续同阶段的日志收成一个节点。
//
// 为什么按**阶段**分段、而不是按 UI 大组分：大组会不连续。UE SOP 里
// code_review / acceptance 归在「开发实现」组，但它们跑在 delivery(打包) **之后** ——
// 真实推进序是
//   development → ue_test_gen → engine_compile → play_test → deploy_ue → code_review → acceptance
// 按大组折就得把「开发实现」拆成两块或者打乱时序，两种都是在骗人。
// 所以：阶段是节点，大组只作为节点标题上的归属标签。

/**
 * 把条目切成连续的阶段段落。`_stage` 相同且相邻的归一段。
 * 同一阶段被返工二次进入 → 自然形成两段，不合并（时序更重要）。
 */
function _timelineStageSegments(items) {
    const groupMeta = {};
    for (const g of (ticketState.lastStageGroups || [])) groupMeta[g.key] = g;

    const segs = [];
    for (const it of items) {
        const stage = it._stage || null;
        const prev = segs[segs.length - 1];
        if (prev && prev.stage === stage) {
            prev.items.push(it);
            continue;
        }
        const gk = it._stage_group || null;
        const gm = groupMeta[gk] || null;
        segs.push({
            stage,
            stageName: it._stage_name || (stage ? stage : '未归类'),
            group: gk,
            groupName: gm ? gm.name : '',
            groupIcon: gm ? gm.icon : '',
            items: [it],
        });
    }
    return segs;
}

function _renderTimelineStageTree(controls, items) {
    if (!items.length) return '';
    // 后端没标阶段（项目无 traits / compose 失败）→ 退回平铺，保持原样可用
    if (!items.some(i => i._stage)) return _renderTimelineGrouped(controls, items, 'p');

    const segs = _timelineStageSegments(items);
    // 只有一段就没有分层的意义，别为了树而树
    if (segs.length < 2) return _renderTimelineGrouped(controls, items, 'p');

    return segs.map((s, i) => _renderTimelineStage(controls, s, i, i === segs.length - 1)).join('');
}

/** 阶段节点默认是否展开：最后一段（正在跑的）+ 出过错的展开，其余收起 */
function _stageDefaultOpen(seg, isLast) {
    if (isLast) return true;
    return seg.items.some(i => i.level === 'error' || i.level === 'warn' || i.level === 'warning');
}

function _renderTimelineStage(controls, seg, idx, isLast) {
    const id = `tls-${idx}`;
    const open = (id in _stageOpenState) ? _stageOpenState[id] : _stageDefaultOpen(seg, isLast);
    const hasRunning = seg.items.some(i => i._running);
    const hasError = seg.items.some(i => i.level === 'error');
    const hasWarn = !hasError && seg.items.some(i => i.level === 'warn' || i.level === 'warning');

    const t0 = _fmtTime(seg.items[0] && seg.items[0].created_at);
    const t1 = _fmtTime(seg.items[seg.items.length - 1] && seg.items[seg.items.length - 1].created_at);
    const span = (t0 && t1 && t0 !== t1) ? `${t0} – ${t1}` : (t0 || '');

    const cls = (hasRunning ? ' ts-running' : '')
              + (hasError ? ' ts-error' : (hasWarn ? ' ts-warn' : ''));
    const groupTag = seg.groupName
        ? `<span class="ts-group">${escHtml(seg.groupIcon || '')} ${escHtml(seg.groupName)}</span>`
        : `<span class="ts-group ts-group-none">未归类</span>`;
    const runningBadge = hasRunning
        ? `<span class="ts-running-badge"><span class="skill-step-spinner">⟳</span> 处理中</span>`
        : '';

    return `
    <div class="timeline-stage${cls}${open ? ' open' : ''}" id="${id}">
        <span class="ts-dot" ${controls.click(event => { event.stopPropagation(); toggleTimelineStage(id); })}
              title="${open ? '收起' : '展开'}该阶段"></span>
        <div class="timeline-stage-header" ${controls.click(() => toggleTimelineStage(id))}>
            <span class="ts-caret">${open ? '▾' : '▸'}</span>
            ${groupTag}
            <span class="ts-name">${escHtml(seg.stageName)}</span>
            ${runningBadge}
            <span class="ts-meta">${seg.items.length} 条${span ? ' · ' + escHtml(span) : ''}</span>
        </div>
        <div class="timeline-stage-body" style="display:${open ? '' : 'none'}">
            ${open ? _renderTimelineGrouped(controls, seg.items, `p${idx}`) : ''}
        </div>
    </div>`;
}

/** 阶段节点展开/收起。首次展开才渲染内部（收起的阶段可能装着上千条）。 */
function toggleTimelineStage(id) {
    const controls = createRenderActions();
    const wrap = document.getElementById(id);
    if (!wrap) return;
    const body = wrap.querySelector('.timeline-stage-body');
    const caret = wrap.querySelector('.ts-caret');
    const willOpen = !(wrap.classList.contains('open'));
    _stageOpenState[id] = willOpen;

    if (willOpen && body && !body.innerHTML.trim()) {
        const m = /^tls-(\d+)$/.exec(id);
        const segs = _timelineStagePool();
        const seg = m && segs[parseInt(m[1], 10)];
        if (seg) controls.mount(body, _renderTimelineGrouped(controls, seg.items, `p${m[1]}`));
    }
    if (body) body.style.display = willOpen ? '' : 'none';
    if (caret) caret.textContent = willOpen ? '▾' : '▸';
    wrap.classList.toggle('open', willOpen);
}

/** 重算阶段段落（懒渲染 / 折叠组回查都要用）。重算比全局缓存好维护。 */
function _timelineStagePool() {
    if (!ticketState.lastTimelineItems) return [];
    const primary = ticketState.lastTimelineItems.filter(i => _timelineItemTier(i) === 'primary' || i._type === 'comment');
    return _timelineStageSegments(primary);
}


// ==================== 时间轴自动折叠 ====================
// 卡死的工单会刷出成千上万条同样的日志：TK-20260817-39e0d4 实测 1815 条里
// 75% 是完全重复的，而且重复单位是个 4 步循环
// （thought_start → llm_call → ToolError → error）连着转了 321 圈。
// 所以不能只按「连续相同」折叠（实测最长同类连续段只有 12），
// 必须识别**周期**才压得下去。

/** 已展开的折叠组 id */
let _expandedTimelineGroups = new Set();

/** 折叠组最多探测的周期长度。太大容易把不相干的条目凑成"循环"。 */
const _TL_MAX_PERIOD = 8;

/**
 * 条目签名：判断两条日志是否"同一类"。
 * 数字全部归一化，否则 `0ms` / `184698ms`、第 1 次 / 第 2 次会被当成不同条目，
 * 循环就断了。
 */
function _timelineSignature(item) {
    if (!item) return '';
    // 人写的评论绝不合并 —— 但**只有人写的**。
    //
    // 这里原来是 `if (item._type === 'comment') return 'c:' + item.id`，注释写着
    // 「评论是人写的」。前提不成立：里程碑评论是 Agent 每轮自动发的，
    // author_type 为 'agent' / 'system'。带上唯一 id 的后果是整个折叠机制失效 ——
    // TK-20260918-23a48b 的重复周期是 5 步
    //   thought_start → thought_done → complete → 【里程碑评论】 → checkpoint
    // 评论卡在第 4 步，每轮签名都不同 → 周期永远匹配不上 → 613 条一条没折，
    // 压缩率 0.0%，而肉眼一看就是同一段转了几十圈。
    //
    // 判定用白名单（只有 agent / system 参与折叠），不用黑名单。
    // 人写的那一侧值是 **'human'**（DB 实测 agent 181 / system 47 / human 8，
    // renderCommentBubble 判的也是 'human'）—— 黑名单写 'user' 就会把 human
    // 漏进折叠里，把唯一真正不该折的东西折掉。白名单错了顶多少折几条，
    // 黑名单错了会吞掉人的话，两种错代价不对等。
    if (item._type === 'comment') {
        const at = item.author_type || '';
        if (at !== 'agent' && at !== 'system') return `c:${item.id}`;
        const cmsg = String(item.content || item._message || '')
            .replace(/\d+/g, '#')
            .replace(/\s+/g, ' ')
            .trim()
            .slice(0, 120);
        return `cm:${at}|${item.author || ''}|${item.phase || ''}|${cmsg}`;
    }
    const msg = String(item._message || '')
        .replace(/\d+/g, '#')
        .replace(/\s+/g, ' ')
        .trim()
        .slice(0, 120);
    return `${item.agent_type || ''}|${item.action || ''}|${item.level || ''}|${msg}`;
}

/**
 * 把条目切成「单条」和「重复循环」两种块。
 *
 * 贪心：每个位置试周期 1..N，取能覆盖最多条目的那个；至少重复 2 轮才折叠。
 */
function _groupTimelineItems(items) {
    const list = items || [];
    // 正在跑的条目单独钉在组末尾，避免被「27× 重复同一条」吃掉，主轴上看不见当前在干啥。
    let cut = list.length;
    while (cut > 0 && list[cut - 1] && list[cut - 1]._running) cut--;
    const rest = list.slice(0, cut);
    const pinned = list.slice(cut);

    const sigs = rest.map(_timelineSignature);
    const groups = [];
    let i = 0;

    while (i < rest.length) {
        let best = null;   // { period, repeats }

        for (let p = 1; p <= _TL_MAX_PERIOD; p++) {
            if (i + p * 2 > rest.length) break;   // 连 2 轮都放不下
            let repeats = 1;
            while (true) {
                const next = i + repeats * p;
                if (next + p > rest.length) break;
                let same = true;
                for (let k = 0; k < p; k++) {
                    if (sigs[i + k] !== sigs[next + k]) { same = false; break; }
                }
                if (!same) break;
                repeats++;
            }
            if (repeats >= 2) {
                const covered = repeats * p;
                // 覆盖更多优先；一样多时取更短的周期（更可能是真循环）
                if (!best || covered > best.repeats * best.period) {
                    best = { period: p, repeats };
                }
            }
        }

        if (best) {
            const len = best.period * best.repeats;
            groups.push({
                type: 'cycle',
                items: rest.slice(i, i + len),
                period: best.period,
                repeats: best.repeats,
            });
            i += len;
        } else {
            groups.push({ type: 'single', item: rest[i] });
            i += 1;
        }
    }
    pinned.forEach(item => groups.push({ type: 'single', item }));
    return groups;
}

/** 循环组的一句话摘要 */
function _timelineGroupLabel(group) {
    const cycle = group.items.slice(0, group.period);
    const agents = [...new Set(cycle.map(c => c.agent_type || c.author).filter(Boolean))];
    const who = agents.length === 1 ? agents[0] : `${agents.length} 个 Agent`;
    const steps = cycle
        // 评论没有 action 字段，落到 '?' 会让摘要读不出那一步是什么
        // （实测 "thought_start → thought_done → complete → ? → checkpoint"）。
        .map(c => c.action || (c._type === 'comment' ? '评论' : '?'))
        .map(a => a.length > 26 ? a.slice(0, 26) + '…' : a)
        .join(' → ');
    return { who, steps };
}

function _renderTimelineGrouped(controls, items, prefix) {
    return _groupTimelineItems(items)
        .map((g, gi) => g.type === 'single'
            ? renderTimelineItem(controls, g.item)
            : _renderTimelineCycle(controls, g, `tlg-${prefix}-${gi}`))
        .join('');
}

function _renderTimelineCycle(controls, group, id) {
    const { items, period, repeats } = group;
    const expanded = _expandedTimelineGroups.has(id);
    const { who, steps } = _timelineGroupLabel(group);

    // 出错的循环单独标色 —— 这类"转圈"基本都是卡死，值得一眼看见
    const hasError = items.some(i => (i.level === 'error' || i.level === 'warn'));

    const t0 = _fmtTime(items[0] && items[0].created_at);
    const t1 = _fmtTime(items[items.length - 1] && items[items.length - 1].created_at);
    const span = (t0 && t1 && t0 !== t1) ? `${t0} – ${t1}` : (t0 || '');

    return `
    <div class="timeline-group${hasError ? ' tg-error' : ''}" id="${id}">
        <div class="timeline-group-header" ${controls.click(() => toggleTimelineGroup(id))}>
            <span class="tg-caret">${expanded ? '▾' : '▸'}</span>
            <span class="tg-badge">↻ ${repeats}×</span>
            <span class="tg-summary">
                <strong>${escHtml(who)}</strong>
                ${period > 1 ? `重复 ${period} 步循环` : '重复同一条'}
                <span class="tg-steps">${escHtml(steps)}</span>
            </span>
            <span class="tg-meta">${items.length} 条${span ? ' · ' + escHtml(span) : ''}</span>
        </div>
        <div class="timeline-group-body" style="display:${expanded ? '' : 'none'}">
            ${expanded ? items.map(i => renderTimelineItem(controls, i)).join('') : ''}
        </div>
    </div>`;
}

/** 折叠组展开/收起。首次展开才渲染内部条目（321 圈 × 4 条一次性铺开会卡）。 */
function toggleTimelineGroup(id) {
    const controls = createRenderActions();
    const wrap = document.getElementById(id);
    if (!wrap) return;
    const body = wrap.querySelector('.timeline-group-body');
    const caret = wrap.querySelector('.tg-caret');
    const willExpand = !_expandedTimelineGroups.has(id);

    if (willExpand) {
        _expandedTimelineGroups.add(id);
        if (body && !body.innerHTML.trim()) {
            const g = _findTimelineGroupById(id);
            if (g) controls.mount(body, g.items.map(i => renderTimelineItem(controls, i)).join(''));
        }
    } else {
        _expandedTimelineGroups.delete(id);
    }
    if (body) body.style.display = willExpand ? '' : 'none';
    if (caret) caret.textContent = willExpand ? '▾' : '▸';
    wrap.classList.toggle('expanded', willExpand);
}

/** 按 id 找回折叠组（懒渲染时要用）。重算一次比全局缓存好维护。
 *
 * id 形如 `tlg-<prefix>-<序号>`，prefix 有两类：
 *   - `s`      → 二级详细日志池（平铺，没分阶段）
 *   - `p<N>`   → 主时间轴第 N 个**阶段节点**内部的池
 * 以前只有 `p`（整条主时间轴一个池），阶段树上线后每个阶段各自成池 ——
 * 正则要是还写死 `(p|s)`，展开阶段里的循环组会一律回查失败、点开是空的。
 */
function _findTimelineGroupById(id) {
    const m = /^tlg-(p(\d+)|p|s)-(\d+)$/.exec(id);
    if (!m || !ticketState.lastTimelineItems) return null;
    let pool;
    if (m[2] !== undefined) {
        const seg = _timelineStagePool()[parseInt(m[2], 10)];
        if (!seg) return null;
        pool = seg.items;
    } else if (m[1] === 'p') {
        pool = ticketState.lastTimelineItems.filter(i => _timelineItemTier(i) === 'primary' || i._type === 'comment');
    } else {
        pool = ticketState.lastTimelineItems.filter(i => _timelineItemTier(i) === 'secondary' && i._type !== 'comment');
    }
    const groups = _groupTimelineItems(pool);
    const g = groups[parseInt(m[3], 10)];
    return (g && g.type === 'cycle') ? g : null;
}

function _fmtTime(ts) {
    if (!ts) return '';
    const s = String(ts);
    const m = /(\d{2}):(\d{2})/.exec(s.slice(11));
    return m ? `${m[1]}:${m[2]}` : '';
}


/**
 * 渲染单个时间轴条目（log 或 comment）
 */
function renderTimelineItem(controls, item) {
    if (item._type === 'comment') {
        return renderCommentBubble(controls, item);
    }
    // log 类型：复用现有 renderLogItem
    return renderLogItem(controls, item, true);
}

/**
 * 渲染评论气泡
 */
function renderCommentBubble(controls, comment) {
    const isHuman = comment.author_type === 'human';
    const authorIcon = isHuman ? '👤' : '🤖';
    const bubbleClass = isHuman ? 'human' : 'agent';
    const deleteBtn = isHuman
        ? `<button class="comment-delete-btn" ${controls.click(() => deleteTicketComment(comment.ticket_id,comment.id))} title="删除">✕</button>`
        : '';

    // agent 评论：hover 时显示回复按钮 + 定位到工单对话面板按钮
    const replyBoxId = 'cmtreply-' + Math.random().toString(36).slice(2);
    const replyBtn = !isHuman
        ? `<button class="comment-reply-btn" title="回复" ${controls.click(event => { event.stopPropagation(); toggleLogCommentBox(replyBoxId); })}>💬</button>`
        : '';
    const locateBtn = !isHuman && comment.ticket_id
        ? `<button class="comment-locate-btn" title="在工单对话中查看" ${controls.click(event => { event.stopPropagation(); locateInTicketFeed(comment.ticket_id,comment.id); })}>↗</button>`
        : '';
    const replyBox = !isHuman ? `
        <div id="${replyBoxId}" class="log-inline-comment-box" data-reply-to-comment-id="${escHtml(comment.id || '')}" style="display:none;">
            <textarea class="log-inline-comment-input" placeholder="回复这条评论…" rows="2"
                ${controls.bind({keydown: (event, node) => { if (event.key === 'Enter' && !event.shiftKey) {
                    event.preventDefault(); submitTicketComment(comment.ticket_id || '', node.parentElement);
                }}})}></textarea>
            <div style="display:flex;gap:6px;justify-content:flex-end;margin-top:4px;">
                <button class="btn-sm" ${controls.click(() => document.getElementById(replyBoxId).style.display='none')}>取消</button>
                <button class="comment-send-btn btn-sm" ${controls.click(() => submitTicketComment(comment.ticket_id || '',document.getElementById(replyBoxId)))}>发送</button>
            </div>
        </div>` : '';

    // 嵌套 agent 回复
    const replies = comment._replies || [];
    const repliesHtml = replies.length > 0
        ? `<div class="comment-replies">${replies.map(r => renderCommentBubble(controls, r)).join('')}</div>`
        : '';

    const commentMediaHtml = Array.isArray(comment._media_paths) && comment._media_paths.length > 0
        ? _renderTimelineMediaGrid(controls, comment._media_paths, comment.ticket_id || '')
        : '';
    const commentReportChips = Array.isArray(comment._report_files) && comment._report_files.length > 0
        ? _renderFileChips(controls, comment._report_files, comment._report_files, comment.ticket_id || '', comment._report_files.length)
        : '';
    const commentTestBar = comment._preview_url
        ? _renderTimelineTestBar(controls, comment, {})
        : '';

    return `
    <div class="comment-bubble ${bubbleClass}" id="comment-${escHtml(comment.id)}">
        <div class="comment-meta">
            <span class="comment-author">${authorIcon} ${escHtml(comment.author)}</span>
            ${comment.phase ? `<span class="log-action" style="font-size:11px;">${escHtml(comment.phase)}</span>` : ''}
            ${deleteBtn}
            <span class="comment-time">${formatTime(comment.created_at)}</span>
            ${replyBtn}${locateBtn}
        </div>
        <div class="comment-content">${escHtml(comment.content)}</div>
        ${commentTestBar}
        ${commentReportChips}
        ${commentMediaHtml}
        ${repliesHtml}
        ${replyBox}
    </div>`;
}

/**
 * 切换详细日志显示/隐藏
 */
function toggleSecondaryLogs() {
    const controls = createRenderActions();
    ticketState.showSecondaryLogs = !ticketState.showSecondaryLogs;
    const el = document.getElementById('secondaryLogsContent');
    const secondary = (ticketState.lastTimelineItems || []).filter(i => _timelineItemTier(i) === 'secondary' && i._type !== 'comment');
    if (el) {
        if (ticketState.showSecondaryLogs && !el.innerHTML.trim()) {
            controls.mount(el, _renderTimelineGrouped(controls, secondary, 's'));
        }
        el.style.display = ticketState.showSecondaryLogs ? '' : 'none';
    }
    const btn = document.getElementById('secondaryLogsToggle');
    if (btn) {
        const count = secondary.length;
        btn.textContent = ticketState.showSecondaryLogs ? `收起工具流水 (${count})` : `工具流水 (${count})`;
    }
}

/**
 * 切换 log 行内评论输入框
 */
function toggleLogCommentBox(boxId) {
    const box = document.getElementById(boxId);
    if (!box) return;
    const isOpen = box.style.display !== 'none';
    box.style.display = isOpen ? 'none' : '';
    if (!isOpen) {
        const ta = box.querySelector('textarea');
        if (ta) { ta.focus(); }
    }
}

/**
 * 提交针对某条 log 的评论（带 reply_to_log_id）
 */
async function submitLogComment(ticketId, logId, boxId) {
    const box = document.getElementById(boxId);
    if (!box) return;
    const ta = box.querySelector('textarea');
    const content = (ta ? ta.value : '').trim();
    if (!content) return;

    const btn = box.querySelector('.comment-send-btn');
    if (btn) btn.disabled = true;
    try {
        await api(`/tickets/${ticketId}/comments`, {
            method: 'POST',
            body: { content, reply_to_log_id: logId },
        });
        if (ta) ta.value = '';
        box.style.display = 'none';
        await _loadUnifiedTimeline(ticketId);
    } catch (e) {
        showToast(e.message || '发送失败', 'error');
    } finally {
        if (btn) btn.disabled = false;
    }
}

/**
 * 发送人工评论
 */
async function submitTicketComment(ticketId, boxEl) {
    // boxEl: 可选，传入自定义输入框容器（回复气泡场景）；否则用全局 #commentInput
    let input, btn;
    if (boxEl) {
        input = boxEl.querySelector('textarea');
        btn   = boxEl.querySelector('.comment-send-btn');
    } else {
        input = document.getElementById('commentInput');
        btn   = document.querySelector('.comment-send-btn');
    }
    if (!input) return;
    const content = input.value.trim();
    if (!content) return;

    if (btn) btn.disabled = true;
    const replyToCommentId = boxEl?.dataset?.replyToCommentId || '';
    const payload = { content };
    if (replyToCommentId) payload.reply_to_comment_id = replyToCommentId;
    try {
        await api(`/tickets/${ticketId}/comments`, {
            method: 'POST',
            body: payload,
        });
        input.value = '';
        if (boxEl) boxEl.style.display = 'none';
        // 刷新时间轴
        await _loadUnifiedTimeline(ticketId);
        showToast('评论已发送，Agent 下次执行时将优先参考', 'success');
    } catch (e) {
        showToast(e.message || '发送失败', 'error');
    } finally {
        if (btn) btn.disabled = false;
    }
}

/**
 * 删除人工评论
 */
async function deleteTicketComment(ticketId, commentId) {
    if (!confirm('确认删除这条评论？')) return;
    try {
        await api(`/tickets/${ticketId}/comments/${commentId}`, { method: 'DELETE' });
        // 从 DOM 直接移除
        const el = document.getElementById(`comment-${commentId}`);
        if (el) el.remove();
        showToast('已删除', 'success');
    } catch (e) {
        showToast(e.message || '删除失败', 'error');
    }
}

/**
 * 刷新时间轴（供外部调用，如 SSE 推送）
 */
async function refreshTimeline(ticketId) {
    if (ticketId && ticketId === ticketState.currentTimelineTicketId) {
        await _loadUnifiedTimeline(ticketId);
    }
}

/**
 * 切换 Agent 讨论区展开/收起
 */
async function toggleAgentDiscuss(ticketId) {
    const body = document.getElementById('agentDiscussBody');
    const toggle = document.getElementById('agentDiscussToggle');
    if (!body) return;

    const isOpen = body.style.display !== 'none';
    body.style.display = isOpen ? 'none' : '';
    if (toggle) toggle.textContent = isOpen ? '▶' : '▼';

    if (!isOpen && body.querySelector('.agent-discuss-loading')) {
        await _loadAgentDiscuss(ticketId, body);
    }
}

/**
 * 加载工单 Agent 对话记录并渲染到讨论区
 */
async function _loadAgentDiscuss(ticketId, container) {
    const controls = createRenderActions();
    if (!projectState.currentProjectId || !ticketId) return;
    try {
        const resp = await originalApi(`/projects/${projectState.currentProjectId}/chat/ticket/${ticketId}/conversations`);
        const messages = resp.messages || [];

        if (messages.length === 0) {
            container.innerHTML = `<div class="agent-discuss-empty">暂无 Agent 对话记录</div>`;
            return;
        }

        container.innerHTML = '';
        for (const msg of messages) {
            if (!msg.content) continue;
            const isUser = msg.role === 'user';
            const agentBadge = msg.agent_type
                ? `<div class="agent-discuss-badge">${escHtml(msg.agent_type)}${msg.action ? ' · ' + escHtml(msg.action) : ''}</div>`
                : '';
            const metaInfo = msg.model
                ? `<span class="agent-discuss-meta">${escHtml(msg.model)} · ${msg.duration_ms || 0}ms · ${msg.input_tokens || 0}→${msg.output_tokens || 0}tok</span>`
                : '';
            const el = document.createElement('div');
            el.className = `agent-discuss-msg ${isUser ? 'user' : 'agent'}`;
            controls.mount(el, `
                <div class="agent-discuss-avatar">${isUser ? '📝' : '🤖'}</div>
                <div class="agent-discuss-bubble">
                    ${agentBadge}
                    <div class="agent-discuss-content">${formatChatContent(controls, msg.content.length > 800 ? msg.content.slice(0, 800) + '…' : msg.content)}</div>
                    <div class="agent-discuss-time">${formatTime(msg.created_at)} ${metaInfo}</div>
                </div>`);
            container.appendChild(el);
        }
    } catch (e) {
        container.innerHTML = `<div class="agent-discuss-empty" style="color:var(--error);">加载失败: ${escHtml(e.message)}</div>`;
    }
}

function _renderTicketPendingGate(controls, gate) {
    if (!gate || (gate._state && gate._state !== 'pending')) return '';
    const card = typeof _buildConfirmVideoGateCardHtml === 'function'
        ? _buildConfirmVideoGateCardHtml(controls, gate)
        : '';
    if (!card) return '';
    return `
    <div class="drawer-section ticket-pending-gate" id="drawerSectionPendingGate">
        ${card}
    </div>`;
}

function _scrollToTicketPendingGate() {
    const el = document.getElementById('drawerSectionPendingGate');
    if (el) {
        el.scrollIntoView({ behavior: 'smooth', block: 'center' });
        return;
    }
    const gate = window._currentDrawerPendingGate;
    if (gate && (gate.session_id || gate._message_id)
        && typeof locateSourceMessage === 'function') {
        locateSourceMessage(gate.session_id || '', gate._message_id || '');
        return;
    }
    if (typeof openTicketLiveChat === 'function') openTicketLiveChat();
}

function renderTicketActions(controls, ticket) {
    let buttons = '';
    if (ticket.status === 'pending') {
        buttons += `<button class="btn btn-primary btn-sm" ${controls.click(() => startTicket(ticket.id))}>▶ 启动</button>`;
    }
    // blocked 工单专属操作：重新诊断 + 解除
    if (ticket.status === 'blocked' && !ticket.provider_pause) {
        buttons += `<button class="btn btn-primary btn-sm" ${controls.click(() => diagnoseTicket(ticket.id))}>🔄 重新诊断</button>`;
        buttons += `<button class="btn btn-sm" ${controls.click(() => unblockTicket(ticket.id))}>↪️ 解除 blocked</button>`;
    }
    if (ticket.status === 'cancelled') {
        buttons += `<button class="btn btn-primary btn-sm" ${controls.click(() => restoreCancelledTicket(ticket.id))}>↪️ 恢复</button>`;
    }
    // 已部署工单：人工复查不符合要求时可打回重做（走 rework 返工链）
    if (ticket.status === 'deployed') {
        buttons += `<button class="btn btn-sm" style="color:var(--warning);" ${controls.click(() => reworkTicket(ticket.id))}>↩️ 打回重做</button>`;
    }
    // 查看 AI 对话按钮（保留属性面板打开，方便用户边看工单边对话）
    buttons += `<button class="btn btn-sm" ${controls.click(() => selectTicketForChat(ticket.id, ticket.title))}>💬 AI 对话</button>`;
    if (ticket.status !== 'deployed' && ticket.status !== 'cancelled') {
        buttons += `<button class="btn btn-sm" style="color:var(--error);" ${controls.click(() => cancelTicket(ticket.id))}>✗ 取消</button>`;
    }
    if (!buttons) return '';
    return `<div class="drawer-section"><h4>操作</h4><div style="display:flex; gap:8px; flex-wrap:wrap;">${buttons}</div></div>`;
}

// ==================== 会话溯源 ====================

/** 渲染工单来源区块（若有 source_message 则显示） */
function renderSourceSection(controls, ticket) {
    const src = ticket.source_message;
    if (!src) return '';
    const timeStr = src.created_at ? formatTime(src.created_at) : '';
    const snippet = src.snippet ? escHtml(src.snippet) : '';
    const msgId = src.message_id || '';
    const sessId = src.session_id || '';
    return `
    <div class="drawer-section source-section">
        <h4>🗨 创建来源</h4>
        <div class="source-message-card">
            <div class="source-meta">
                <span class="source-time">来自会话 · ${timeStr}</span>
                <button class="btn-sm source-locate-btn"
                        ${controls.click(() => locateSourceMessage(sessId,msgId))}
                        title="跳转到原始对话位置">↗ 定位到对话</button>
            </div>
            ${snippet ? `<div class="source-snippet">「${snippet}${snippet.length >= 120 ? '…' : ''}」</div>` : ''}
        </div>
    </div>`;
}

/** 导航到来源消息（切换 session + 滚动高亮） */
async function locateSourceMessage(sessionId, messageId) {
    if (!sessionId && !messageId) return;
    // 确保聊天面板已打开
    if (typeof adsShell !== 'undefined' && adsShell.isProjectShell()) {
        adsShell.openRight({ tab: 'chat' });
        await new Promise(r => setTimeout(r, 300));
    } else if (typeof chatState.chatPanelOpen !== 'undefined' && !chatState.chatPanelOpen
        && typeof toggleChatPanel === 'function') {
        toggleChatPanel();
        await new Promise(r => setTimeout(r, 300));
    }
    // 若有 sessionId 且和当前不同，切换 session
    if (sessionId && sessionId !== projectState.currentChatSessionId
        && typeof switchChatSession === 'function') {
        try { await switchChatSession(sessionId); }
        catch (_) {}
        await new Promise(r => setTimeout(r, 400));
    }
    // 定位消息元素并高亮
    const el = messageId
        ? document.querySelector(`[data-msg-id="${CSS.escape(messageId)}"]`)
        : null;
    if (el) {
        el.scrollIntoView({ behavior: 'smooth', block: 'center' });
        el.classList.add('source-msg-highlight');
        setTimeout(() => el.classList.remove('source-msg-highlight'), 2200);
    } else {
        showToast('对话消息未在当前视图中，已切换到对应会话', 'info');
    }
}

// ==================== 诊断面板 ====================

function _parseTicketJson(raw) {
    if (!raw) return {};
    if (typeof raw === 'object') return raw;
    try {
        const parsed = JSON.parse(raw);
        return parsed && typeof parsed === 'object' ? parsed : {};
    } catch {
        return {};
    }
}

const _SKILL_BLOCK_LABELS = {
    'director-prompts': '分镜 Prompt',
    'director-visual': '人物与音色',
    'director-script': '讲稿与拆解',
    'director-brief': '视频简报',
    'director-clip-trial': '试生成片段',
    'director-batch-gen': '批量生成',
};

function _ticketFileList(ticket) {
    const files = [];
    const seen = new Set();
    const add = (p) => {
        const s = String(p || '').replace(/\\/g, '/').trim();
        if (!s || s.endsWith('.ads-waiting-human.json') || seen.has(s)) return;
        seen.add(s);
        files.push(s);
    };
    const result = _parseTicketJson(ticket && ticket.result);
    (result.outputs || []).forEach(add);
    (result.artifacts || []).forEach(a => add(a && typeof a === 'object' ? a.path : a));
    const of = ticket && ticket.output_files;
    if (Array.isArray(of)) of.forEach(add);
    ((ticket && ticket.artifacts) || []).forEach(a => add(a && typeof a === 'object' ? a.path : a));
    return files;
}

function _explainTicketBlock(ticket) {
    const diagnosis = _parseTicketJson(ticket && ticket.diagnosis);
    if (diagnosis && diagnosis.symptom) {
        if ((!diagnosis.related_files || !diagnosis.related_files.length) && ticket) {
            diagnosis.related_files = _ticketFileList(ticket).slice(0, 12);
        }
        return diagnosis;
    }
    const result = _parseTicketJson(ticket && ticket.result);
    const skillId = result.skill_id || '';
    const skillStatus = result.skill_status || '';
    const msg = String(result.message || result.error || '').trim();
    const label = _SKILL_BLOCK_LABELS[skillId] || skillId || '当前阶段';
    const files = _ticketFileList(ticket).slice(0, 12);
    const isTimeout = skillStatus === 'budget_exceeded' || /超时|timeout/i.test(msg);
    if (isTimeout) {
        return {
            symptom: `${label} 超时，工单已阻塞`,
            root_cause: `${msg || '调用超时'}。这是预算到点被掐断，不是上一阶段产物坏了。`
                + (skillId === 'director-prompts'
                    ? ' 缺的是这一步要写的 shot_prompts.md。人物设定 / 场景 / 音色如果已经在产出里，重跑这一步即可。'
                    : ''),
            severity: 'medium',
            suggested_actions: [
                { action: '解除 blocked，从当前阶段重跑（上一阶段产物还在）', who: 'user', priority: 1 },
                { action: '打开后台任务，看超时前写到了哪一步', who: 'user', priority: 2 },
            ],
            related_files: files,
            note: '根据失败结果本地说明，未再调模型',
        };
    }
    return {
        symptom: `${label} 失败，工单已阻塞`,
        root_cause: msg || `${skillId || 'Agent'} 返回 ${skillStatus || 'error'}`,
        severity: 'medium',
        suggested_actions: [
            { action: '打开后台任务看完整失败日志', who: 'user', priority: 1 },
            { action: '解除 blocked 后从当前阶段重跑', who: 'user', priority: 2 },
        ],
        related_files: files,
        note: '根据失败结果本地说明，未再调模型',
    };
}

function lightaiPauseCard(controls, ticket) {
    const p = ticket.provider_pause, pid = projectState.currentProjectId;
    const base = '/projects/'+encodeURIComponent(pid)+'/tickets/'+encodeURIComponent(ticket.id)+'/lightai-pause/';
    const op = async (name,btn) => {
        const card = btn.closest('.ticket-blocked-card');
        const test = card.querySelector('[data-pause-check]'), start = card.querySelector('[data-pause-resume]');
        const line = card.querySelector('[role=status]');
        const current = () => card.isConnected && projectState.currentProjectId === pid;
        test.disabled = true;
        if (start) start.disabled = true;
        line.textContent = name === 'check' ? '正在测试已保存的连接…' : '正在验证连接并恢复原阶段…';
        try {
            const opts = {method:'POST'};
            if (name==='resume' && p.requires_reconciliation) {
                const note=card.querySelector('textarea').value.trim();
                if (note.length<8) { line.textContent='请先填写原任务未受理或已失败的供应商核查依据（至少 8 个字）。'; start.disabled=false;return; }
                opts.body={reconciliation:note};
            }
            const res = await api(base+name+'?pause_id='+encodeURIComponent(p.pause_id), opts);
            if (!current()) return;
            if (name === 'check') {
                const health = lightAIConnectionResult(res);
                const ok = health.status === 'ok';
                line.textContent = '已保存的 Key：' + (health.message || '连接测试失败').replace(/[；。]$/, '') + (ok && start ? '；点击「继续工作流」才会启动。' : '；工单仍暂停。');
                if (start) start.disabled = !ok;
            } else {
                line.textContent = res.message;
                showToast(res.message,'success');
                await openTicketDrawer(ticket.id);
                if (projectState.currentProjectId===pid) refreshBoard();
            }
        } catch(e) { if(current()) line.textContent=e.message; }
        finally { if(current()) test.disabled=false; }
    };
    return `<div class="ticket-blocked-card" id="drawerSectionBlocked">
        <div class="ticket-blocked-head"><span aria-hidden="true">⏸</span><strong>工作流已暂停 · 等待 Light AI</strong></div>
        <p class="ticket-blocked-why">上次暂停原因：${escHtml(p.message)}。停在「${escHtml(getStatusLabel(p.stage))}」，已有产物保留。</p>
        ${p.requires_reconciliation?`<label>原任务 ${escHtml(p.job_id||'')} 的核查依据<textarea maxlength="500" placeholder="仍在处理请等待；已有结果请取回。仅在确认未受理或已失败后填写依据。"></textarea></label>`:''}
        <p role="status" aria-live="polite">${p.can_resume?'连接恢复后仍保持暂停，等待你手动启动。':'请先核实上一次云端请求，避免重复生成。'}</p>
        <div class="ticket-blocked-foot">
        <button type="button" class="btn btn-sm" ${controls.click(async()=>{
            const cfg = await import('./model-settings.js'); await cfg.showLLMConfigModal(); cfg.switchAICfgTab('lightai');
        })}>配置 Light AI</button>
        <button type="button" class="btn btn-sm" data-pause-check ${controls.click((_e,b)=>op('check',b))}>测试连接</button>
        ${p.can_resume?`<button type="button" class="btn btn-primary btn-sm" data-pause-resume disabled ${controls.click((_e,b)=>op('resume',b))}>▶ 继续工作流</button>`:''}
        </div></div>`;
}

function _renderTicketBlockedCard(controls, ticket) {
    if (ticket.provider_pause) return lightaiPauseCard(controls,ticket);
    const d = _explainTicketBlock(ticket);
    const actions = (d.suggested_actions || []).slice(0, 4)
        .map(a => `<li>${escHtml(a.action || '')}</li>`).join('');
    const files = (d.related_files || []).slice(0, 8).map(f => {
        const short = String(f).replace(/\\/g, '/').split('/').slice(-2).join('/');
        return `<code class="diagnosis-file" ${controls.click(() => openRepoFileFromChat(f))}>${escHtml(short)}</code>`;
    }).join(' ');
    const tid = ticket.id || '';
    return `
    <div class="ticket-blocked-card" id="drawerSectionBlocked">
        <div class="ticket-blocked-head">
            <span class="ticket-blocked-icon">⛔</span>
            <strong>${escHtml(d.symptom || '工单已阻塞')}</strong>
        </div>
        <p class="ticket-blocked-why">${escHtml(d.root_cause || '')}</p>
        ${actions ? `<ol class="ticket-blocked-next">${actions}</ol>` : ''}
        ${files ? `<div class="ticket-blocked-files"><span>已有产物</span> ${files}</div>` : ''}
        <div class="ticket-blocked-foot">
            <a class="action-link" ${controls.click(() => unblockTicket(tid))}>↪️ 解除 blocked</a>
            <a class="action-link" ${controls.click(() => openTicketLiveTask(tid))}>📟 后台任务</a>
            <a class="action-link" ${controls.click(() => scrollDrawerSection('drawerSectionArtifacts'))}>产出</a>
        </div>
    </div>`;
}

function renderDiagnosisPanel(controls, ticket) {
    // blocked 说明已经钉在抽屉最上面；这里不再放「诊断正在进行中」空壳。
    if (ticket.status === 'blocked' || !ticket.diagnosis) return '';
    let d;
    try { d = typeof ticket.diagnosis === 'string' ? JSON.parse(ticket.diagnosis) : ticket.diagnosis; }
    catch (e) { return ''; }
    if (!d || typeof d !== 'object') return '';

    const sev = ['low', 'medium', 'high'].includes(d.severity) ? d.severity : 'medium';
    const sevLabel = { low: '低', medium: '中', high: '高' }[sev];
    const conf = typeof d.confidence === 'number' ? (d.confidence * 100).toFixed(0) + '%' : '?';
    const actions = (d.suggested_actions || [])
        .slice(0, 4)
        .map(a => `
            <li>
                <span class="diagnosis-who">[${escHtml(a.who || '?')}]</span>
                <span class="diagnosis-action-text">${escHtml(a.action || '')}</span>
            </li>
        `).join('');
    const files = (d.related_files || []).slice(0, 5)
        .map(f => `<code class="diagnosis-file" draggable="true" data-file-path="${escapeHtml(f)}" ${controls.click(() => openRepoFileFromChat(String(f)))} style="cursor:pointer;">${escHtml(f)}</code>`).join(' ');
    const kbHits = (d.knowledge_hits || []).slice(0, 3).map(h => {
        const id = String(h.id || '');
        const name = escapeHtml(h.display_name || h.filename || '文档');
        return `<a class="chat-kb-link" href="#" draggable="true" data-kb-id="${escapeHtml(id)}" data-kb-title="${name}" ${controls.click(event => { event.preventDefault(); openKnowledgeDocFromChat(id); })}>${name}</a>`;
    }).join(' · ');

    return `
    <div class="drawer-section diagnosis-panel sev-${sev}">
        <h4>🩺 诊断结果
            <span class="diagnosis-meta">
                严重度 <span class="diagnosis-sev-label">${sevLabel}</span> · 置信度 ${conf}
            </span>
        </h4>
        <div class="diagnosis-row"><span class="diagnosis-label">现象</span><span>${escHtml(d.symptom || '-')}</span></div>
        <div class="diagnosis-row"><span class="diagnosis-label">根因</span><span>${escHtml(d.root_cause || '-')}</span></div>
        ${actions ? `<div class="diagnosis-row"><span class="diagnosis-label">建议</span><ol class="diagnosis-actions">${actions}</ol></div>` : ''}
        ${files ? `<div class="diagnosis-row"><span class="diagnosis-label">相关文件</span><span>${files}</span></div>` : ''}
        ${kbHits ? `<div class="diagnosis-row"><span class="diagnosis-label">知识库</span><span>${kbHits}</span></div>` : ''}
        ${d.note ? `<div class="diagnosis-footer">${escHtml(d.note)}</div>` : ''}
        ${d.created_at ? `<div class="diagnosis-footer">诊断时间: ${escHtml(d.created_at.replace('T', ' ').slice(0, 19))}</div>` : ''}
    </div>`;
}

async function diagnoseTicket(ticketId) {
    if (!projectState.currentProjectId) return;
    try {
        await api(`/projects/${projectState.currentProjectId}/tickets/${ticketId}/diagnose`, { method: 'POST' });
        showToast('诊断已触发，稍候自动更新', 'info');
    } catch (e) {
        showToast(`诊断触发失败: ${e.message}`, 'error');
    }
}

async function unblockTicket(ticketId) {
    if (!projectState.currentProjectId) return;
    const pid = projectState.currentProjectId;
    let reuse;
    // 视频/内容 SOP 没有 architecture：不要默认踢到 architecture_done（会永久停在审核中）。
    let OPTIONS = [
        ['architecture_done', '退回开发（推荐）— 保留架构，重写代码'],
        ['pending',           '从头重跑 — 需求/架构/开发全走一遍'],
        ['development_done',  '跳过开发 — 直接进审查/验收'],
    ];
    try {
        const data = await api(`/projects/${projectState.currentProjectId}/tickets/${ticketId}/unblock-targets`);
        if (data.provider_pause) {
            if (projectState.currentProjectId === pid) await openTicketDrawer(ticketId);
            return;
        }
        const targets = data.targets || [];
        if (targets.length) {
            OPTIONS = targets.map(t => [t.status, t.label]);
        }
        reuse = data.reuse_trial;
        if (reuse) OPTIONS.unshift(['reuse_trial', reuse.label]);
    } catch {
        const traits = _projectTraitsList(projectState.currentProject);
        const isMedia = traits.includes('category:video')
            || traits.includes('pipeline:video')
            || traits.includes('pipeline:content');
        if (isMedia) {
            OPTIONS = [
                ['planning_done', '重跑卡住的阶段（推荐）— 从策划完成后继续'],
                ['pending',       '从头重跑 — 策划起整条链路'],
            ];
        }
    }
    const menu = OPTIONS.map(([, label], i) => `${i + 1}. ${label}`).join('\n');
    const pick = prompt(
        `解除 blocked 后从哪里继续？输入序号：\n\n${menu}\n\n`
        + `（解除会清零 reject 计数，工单重新获得 5 次机会）`,
        '1',
    );
    if (!pick) return;
    const idx = parseInt(pick.trim(), 10) - 1;
    const target = OPTIONS[idx]?.[0];
    if (!target) { showToast('序号无效，已取消', 'error'); return; }
    try {
        if (pid !== projectState.currentProjectId) return;
        if (target === 'reuse_trial') {
            const res = await api(`/projects/${pid}/tickets/${ticketId}/reuse-trial?source_ticket_id=${encodeURIComponent(reuse.source_ticket_id)}`, {method:'POST'});
            showToast(res.message, 'success');
            await refreshBoard();
            await openTicketDrawer(ticketId);
            return;
        }
        const res = await api(`/projects/${pid}/tickets/${ticketId}/unblock?target_status=${encodeURIComponent(target)}`, { method: 'POST' });
        const cleared = res.reject_count_cleared
            ? `，已清零 ${res.reject_count_cleared} 次 reject` : '';
        showToast(`已解除 → ${target}${cleared}`, 'success');
        closeDrawer();
        setTimeout(refreshBoard, 500);
    } catch (e) {
        showToast(`解除失败: ${e.message}`, 'error');
    }
}

async function restoreCancelledTicket(ticketId) {
    if (!projectState.currentProjectId) return;
    let OPTIONS = [
        ['pending', '从头重跑'],
    ];
    try {
        const data = await api(`/projects/${projectState.currentProjectId}/tickets/${ticketId}/restore-targets`);
        const targets = data.targets || [];
        if (targets.length) {
            OPTIONS = targets.map(t => [t.status, t.label]);
        }
    } catch {
        OPTIONS = [
            ['pending', '从头重跑 — 策划起整条链路'],
        ];
    }
    const menu = OPTIONS.map(([, label], i) => `${i + 1}. ${label}`).join('\n');
    const pick = prompt(
        `恢复已取消工单，从哪里继续？输入序号：\n\n${menu}\n\n`
        + `会清掉生图阻塞标记，然后重新派单（不会接着上次的 CLI 对话）。`,
        '1',
    );
    if (!pick) return;
    const idx = parseInt(pick.trim(), 10) - 1;
    const target = OPTIONS[idx]?.[0];
    if (!target) { showToast('序号无效，已取消', 'error'); return; }
    try {
        const res = await api(
            `/projects/${projectState.currentProjectId}/tickets/${ticketId}/restore?target_status=${encodeURIComponent(target)}`,
            { method: 'POST' },
        );
        if (window._TICKET_STOPPED) delete window._TICKET_STOPPED[ticketId];
        showToast(res?.message || `已恢复 → ${target}`, 'success');
        closeDrawer();
        setTimeout(refreshBoard, 500);
    } catch (e) {
        showToast(`恢复失败: ${e.message}`, 'error');
    }
}

export {
    _loadUnifiedTimeline,
    _renderTicketBlockedCard,
    _renderTicketPendingGate,
    _scrollToTicketPendingGate,
    _syncDrawerStatusPill,
    jumpToActiveTimelineStep,
    locateSourceMessage,
    refreshTimeline,
    renderCommentBubble,
    renderDiagnosisPanel,
    renderSourceSection,
    renderTicketActions,
    restoreCancelledTicket,
    scrollDrawerSection,
    submitLogComment,
    submitTicketComment,
    toggleLogCommentBox,
    toggleSecondaryLogs,
    unblockTicket,
};
