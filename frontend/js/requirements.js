import { closeModal, getStatusLabel, openModal, showToast, toDisplayStatus } from './agents.js';
import { api } from './api.js';
import { getStatusColor } from './commands.js';
import { showCreateDirectTicketModal } from './delivery.js';
import { createRenderActions } from './dom/list-controls.js';
import { escHtml } from './dom/text.js';
import { deleteReq, openPipeline, showRequirementDetail } from './pipeline.js';
import { loadRequirementFilter, refreshBoard, updateTicketStatus } from './projects.js';
import { invalidateCanvasOverview } from './project-canvas.js';
import { projectState } from './state.js';
import { openTicketDrawer } from './ticket-drawer.js';
import { locateSourceMessage } from './timeline.js';
import { formatDateTime } from './workspace-files.js';
import { ticketMenuEvents } from './ticket-trash.js';

// ==================== 需求管理 ====================

function showCreateRequirementModal() {
    if (!projectState.currentProjectId) {
        showToast('请先进入一个项目', 'warning');
        return;
    }
    document.getElementById('reqTitle').value = '';
    document.getElementById('reqDescription').value = '';
    document.getElementById('reqPriority').value = 'medium';
    document.getElementById('reqModule').value = '';
    document.getElementById('reqUseAigc').checked = false;
    openModal('createRequirementModal');
}

async function submitRequirement() {
    const title = document.getElementById('reqTitle').value.trim();
    const description = document.getElementById('reqDescription').value.trim();
    const priority = document.getElementById('reqPriority').value;
    const module = document.getElementById('reqModule').value.trim();
    const useAigc = document.getElementById('reqUseAigc')?.checked ?? false;

    if (!title || !description) {
        showToast('请填写需求标题和描述', 'warning');
        return;
    }

    try {
        // 1. 创建需求
        const pid=projectState.currentProjectId;
        const reqData = await api(`/projects/${pid}/requirements`, {
            method: 'POST',
            body: { title, description, priority, module: module || null, use_aigc: useAigc },
        });
        invalidateCanvasOverview(pid,reqData.id);
        showToast(`需求「${title}」已提交`, 'success');
        closeModal('createRequirementModal');

        // 2. 触发拆单
        showToast('正在 AI 拆单，请稍候...', 'info');
        await api(`/projects/${pid}/requirements/${reqData.id}/decompose`, {
            method: 'POST',
        });
        showToast('拆单已启动，Agent 将自动处理', 'success');

        // 刷新看板和需求列表
        loadRequirementFilter();
        setTimeout(() => {
            refreshBoard();
            loadRequirements();
        }, 2000);
    } catch (e) {
        showToast(`提交失败: ${e.message}`, 'error');
    }
}

// 缓存需求关联工单数据（用于折叠展开）
let reqTicketsCache = {};

async function loadRequirements() {
    const controls = createRenderActions();
    if (!projectState.currentProjectId) return;
    const list = document.getElementById('requirementList');
    reqTicketsCache = {};

    try {
        const data = await api(`/projects/${projectState.currentProjectId}/requirements`);
        const reqs = data.requirements || [];

        if (reqs.length === 0) {
            list.innerHTML = `
                <div class="empty-state">
                    <div class="emoji">📋</div>
                    <p>暂无需求，点击「提交需求」开始吧</p>
                </div>`;
            return;
        }

        // TAPD 风格表格视图 + 可折叠关联工单
        let html = `
        <div class="req-table-header">
            <span class="req-table-summary">${escHtml(projectState.currentProject?.name || '项目')} <span class="req-table-count">(${reqs.length})</span></span>
        </div>
        <table class="req-table">
            <thead>
                <tr>
                    <th class="col-expand" style="width:32px;"></th>
                    <th class="col-title">标题</th>
                    <th class="col-status">状态</th>
                    <th class="col-priority">优先级</th>
                    <th class="col-tickets">工单</th>
                    <th class="col-module">模块</th>
                    <th class="col-time">创建时间</th>
                    <th class="col-actions">操作</th>
                </tr>
            </thead>
            <tbody>`;

        // standalone 需求置顶
        const sortedReqs = [...reqs].sort((a, b) =>
            (a.status === 'standalone' ? -1 : 1) - (b.status === 'standalone' ? -1 : 1)
        );

        sortedReqs.forEach(r => {
            const isStandalone = r.status === 'standalone';
            const priorityMap = {
                critical: { label: '紧急', cls: 'critical' },
                high: { label: 'High', cls: 'high' },
                medium: { label: 'Middle', cls: 'medium' },
                low: { label: 'Low', cls: 'low' },
            };
            const pInfo = priorityMap[r.priority] || { label: r.priority, cls: 'medium' };
            const ticketCount = r.ticket_count || 0;
            const titleIcon = isStandalone ? '🗂 ' : '';
            const rowCls = isStandalone ? 'req-table-row standalone-req-row' : 'req-table-row';
            const standaloneBtn = isStandalone
                ? `<button class="btn-icon req-action-btn" style="color:var(--primary);" ${controls.click(event => { event.stopPropagation(); showCreateDirectTicketModal(); })} title="直接创建工单">✚</button>`
                : '';

            html += `
                <tr class="${rowCls}" data-req-id="${r.id}">
                    <td class="col-expand" ${controls.click((event, node) => { event.stopPropagation(); toggleReqTickets(r.id, node); })}>
                        ${ticketCount > 0 ? `<span class="req-expand-arrow" id="arrow-${r.id}">▶</span>` : '<span style="width:14px;display:inline-block;"></span>'}
                    </td>
                    <td class="col-title" ${controls.click(() => isStandalone ? showCreateDirectTicketModal() : openPipeline(r.id))}>
                        <span class="req-table-title">${titleIcon}${escHtml(r.title)}</span>
                        ${isStandalone ? `<span class="req-table-desc" style="color:var(--primary);opacity:0.7;">点击直接创建工单 · ${ticketCount} 个工单</span>` : ''}
                        ${!isStandalone && r.branch_name ? `<span class="req-branch-tag" title="${escHtml(r.branch_name)}">🌿 ${escHtml(r.branch_name)}</span>` : ''}
                        ${!isStandalone && r.description ? `<span class="req-table-desc">${escHtml(r.description)}</span>` : ''}
                    </td>
                    <td class="col-status">
                        ${isStandalone
                            ? `<span class="req-status-tag" style="background:rgba(99,102,241,0.15);color:var(--ads-c-a78bfa);border:1px solid rgba(99,102,241,0.3);">独立工单桶</span>`
                            : `<span class="req-status-tag ${r.status}">${getStatusLabel(r.status)}</span>`}
                    </td>
                    <td class="col-priority"><span class="req-priority-tag ${pInfo.cls}">${escHtml(pInfo.label)}</span></td>
                    <td class="col-tickets">${ticketCount}</td>
                    <td class="col-module">${escHtml(r.module || '-')}</td>
                    <td class="col-time">${formatDateTime(r.created_at)}</td>
                    <td class="col-actions" ${controls.click(event => event.stopPropagation())}>
                        ${standaloneBtn}
                        <button class="btn-icon req-action-btn" ${controls.click(() => showRequirementDetail(r.id))} title="详情">📋</button>
                        ${!isStandalone && r.source_message_id
                            ? `<button class="btn-icon req-action-btn" title="查看创建会话" ${controls.click(() => locateSourceMessage(r.source_session_id || '', r.source_message_id || ''))}>🗨</button>`
                            : ''}
                        <button class="btn-icon req-action-btn req-delete-btn" ${controls.click(() => deleteReq(r.id, r.title))} title="删除">🗑️</button>
                    </td>
                </tr>
                <tr class="req-tickets-row" id="req-tickets-${r.id}" style="display:none;">
                    <td colspan="8" class="req-tickets-cell">
                        <div class="req-tickets-container" id="req-tickets-container-${r.id}">
                            <div style="padding:12px; color:var(--text-muted); font-size:12px;">加载中...</div>
                        </div>
                    </td>
                </tr>`;
        });

        html += '</tbody></table>';
        controls.mount(list, html);
    } catch (e) {
        list.innerHTML = `<div class="empty-state"><p>加载失败: ${escHtml(e.message)}</p></div>`;
    }
}

/** 切换需求下关联工单的折叠/展开 */
async function toggleReqTickets(reqId, tdEl) {
    const row = document.getElementById(`req-tickets-${reqId}`);
    const arrow = document.getElementById(`arrow-${reqId}`);
    if (!row) return;

    const isVisible = row.style.display !== 'none';
    if (isVisible) {
        row.style.display = 'none';
        if (arrow) arrow.classList.remove('expanded');
        return;
    }

    row.style.display = 'table-row';
    if (arrow) arrow.classList.add('expanded');

    // 如果已加载过，直接显示
    if (reqTicketsCache[reqId]) {
        renderReqTicketsSubTable(reqId, reqTicketsCache[reqId]);
        return;
    }

    // 从 API 获取需求详情（含工单列表）
    try {
        const data = await api(`/projects/${projectState.currentProjectId}/requirements/${reqId}`);
        const tickets = data.tickets || [];
        reqTicketsCache[reqId] = tickets;
        renderReqTicketsSubTable(reqId, tickets);
    } catch (e) {
        const container = document.getElementById(`req-tickets-container-${reqId}`);
        if (container) container.innerHTML = `<div style="padding:12px; color:var(--error); font-size:12px;">加载失败: ${escHtml(e.message)}</div>`;
    }
}

/** 渲染需求下折叠的工单子表格 */
function renderReqTicketsSubTable(reqId, tickets) {
    const controls = createRenderActions();
    const container = document.getElementById(`req-tickets-container-${reqId}`);
    if (!container) return;

    if (tickets.length === 0) {
        container.innerHTML = `<div style="padding:12px; color:var(--text-muted); font-size:12px;">暂无关联工单</div>`;
        return;
    }

    let html = `<table class="req-sub-ticket-table">
        <thead><tr>
            <th>工单标题</th>
            <th style="width:90px;">状态</th>
            <th style="width:70px;">类型</th>
            <th style="width:80px;">模块</th>
            <th style="width:100px;">Agent</th>
            <th style="width:60px;">优先级</th>
        </tr></thead><tbody>`;

    tickets.forEach(t => {
        const statusColor = getStatusColor(t.status);
        const priorityLabel = {1:'P1',2:'P2',3:'P3',4:'P4',5:'P5'};
        const pLabel = priorityLabel[t.priority] || `P${t.priority}`;

        html += `<tr class="req-sub-ticket-row" ${controls.click(() => openTicketDrawer(t.id))}>
            <td>
                <span class="req-sub-ticket-title">${escHtml(t.title)}</span>
            </td>
            <td><span class="ticket-status-dot" style="background:${statusColor};"></span> ${escHtml(t.status_label || getStatusLabel(t.status))}</td>
            <td><span class="tag tag-type" style="font-size:11px;">${escHtml(t.type || 'feature')}</span></td>
            <td>${escHtml(t.module || '-')}</td>
            <td>${t.assigned_agent ? `<span class="tag tag-agent" style="font-size:11px;">${escHtml(t.assigned_agent)}</span>` : '<span style="color:var(--text-muted);">-</span>'}</td>
            <td><span class="tag tag-priority-${t.priority}" style="font-size:11px;">${pLabel}</span></td>
        </tr>`;
    });

    html += '</tbody></table>';
    controls.mount(container, html);
}

// ==================== 工单关系图（SVG 拓扑 + 连线） ====================

/** 加载工单关系图 */
async function loadTicketGraph() {
    if (!projectState.currentProjectId) return;
    const container = document.getElementById('ticketGraphContainer');
    if (!container) return;

    // 填充需求筛选
    await _populateGraphReqFilter();

    const reqFilter = document.getElementById('graphReqFilter')?.value || '';
    let url = `/projects/${projectState.currentProjectId}/ticket-graph`;
    if (reqFilter) url += `?requirement_id=${reqFilter}`;

    try {
        const data = await api(url);
        renderTicketGraph(container, data.nodes || [], data.edges || []);
    } catch (e) {
        container.innerHTML = `<div class="empty-state"><div class="emoji">❌</div><p>加载失败: ${escHtml(e.message)}</p></div>`;
    }
}

async function _populateGraphReqFilter() {
    const sel = document.getElementById('graphReqFilter');
    if (!sel || !projectState.currentProjectId) return;
    try {
        const data = await api(`/projects/${projectState.currentProjectId}/requirements`);
        const reqs = data.requirements || [];
        const current = sel.value;
        sel.innerHTML = '<option value="">全部需求</option>';
        reqs.forEach(r => {
            sel.innerHTML += `<option value="${r.id}" ${r.id === current ? 'selected' : ''}>${escHtml(r.title)}</option>`;
        });
    } catch (e) { /* ignore */ }
}

/** 使用 SVG 渲染工单关系图 */
function renderTicketGraph(container, nodes, edges) {
    const controls = createRenderActions();
    if (nodes.length === 0) {
        container.innerHTML = `<div class="empty-state"><div class="emoji">🔗</div><p>暂无工单数据</p></div>`;
        return;
    }

    // === 布局算法：按层级分层排列 ===
    // 1. 分离父节点（无 parent_ticket_id）和子节点
    const nodeMap = {};
    nodes.forEach(n => { nodeMap[n.id] = n; });

    // 2. 计算入度（依赖关系），做拓扑排序分层
    const depEdges = edges.filter(e => e.type === 'dependency');
    const parentEdges = edges.filter(e => e.type === 'parent_child');

    // 父节点：顶层工单（无 parent_ticket_id）
    const topNodes = nodes.filter(n => !n.parent_ticket_id);
    const childNodes = nodes.filter(n => n.parent_ticket_id);

    // 拓扑排序确定层级
    const inDegree = {};
    const adjList = {};  // source → [targets]
    topNodes.forEach(n => { inDegree[n.id] = 0; adjList[n.id] = []; });

    depEdges.forEach(e => {
        if (inDegree[e.target] !== undefined) {
            inDegree[e.target] = (inDegree[e.target] || 0) + 1;
        }
        if (adjList[e.source]) adjList[e.source].push(e.target);
    });

    // BFS 分层
    const layers = [];
    const assigned = new Set();
    let queue = topNodes.filter(n => (inDegree[n.id] || 0) === 0).map(n => n.id);
    if (queue.length === 0) queue = topNodes.map(n => n.id); // fallback

    while (queue.length > 0) {
        const layer = [];
        const nextQueue = [];
        queue.forEach(id => {
            if (!assigned.has(id)) {
                assigned.add(id);
                layer.push(id);
            }
        });
        layers.push(layer);

        layer.forEach(id => {
            (adjList[id] || []).forEach(targetId => {
                if (!assigned.has(targetId)) {
                    inDegree[targetId] = (inDegree[targetId] || 1) - 1;
                    if (inDegree[targetId] <= 0) {
                        nextQueue.push(targetId);
                    }
                }
            });
        });
        queue = nextQueue;
        if (layers.length > 20) break; // 安全阀
    }

    // 未分配的节点放最后一层
    topNodes.forEach(n => {
        if (!assigned.has(n.id)) {
            if (layers.length === 0) layers.push([]);
            layers[layers.length - 1].push(n.id);
        }
    });

    // === 计算坐标 ===
    const NODE_W = 220, NODE_H = 72, CHILD_H = 50;
    const GAP_X = 80, GAP_Y = 40, CHILD_GAP = 6;
    const PADDING = 40;

    const positions = {};  // id → {x, y, w, h}

    // 计算每层节点的总高度（含子节点）
    function getNodeTotalHeight(nodeId) {
        const children = childNodes.filter(c => c.parent_ticket_id === nodeId);
        return NODE_H + children.length * (CHILD_H + CHILD_GAP);
    }

    let maxX = 0, maxY = 0;

    layers.forEach((layer, layerIdx) => {
        const x = PADDING + layerIdx * (NODE_W + GAP_X);
        let y = PADDING;

        layer.forEach(nodeId => {
            const totalH = getNodeTotalHeight(nodeId);
            positions[nodeId] = { x, y, w: NODE_W, h: NODE_H };

            // 子节点在父节点下方
            const children = childNodes.filter(c => c.parent_ticket_id === nodeId);
            children.forEach((child, ci) => {
                const cy = y + NODE_H + ci * (CHILD_H + CHILD_GAP);
                positions[child.id] = { x: x + 24, y: cy, w: NODE_W - 24, h: CHILD_H };
            });

            y += totalH + GAP_Y;
        });

        if (y > maxY) maxY = y;
        if (x + NODE_W > maxX) maxX = x + NODE_W;
    });

    const svgW = maxX + PADDING;
    const svgH = maxY + PADDING;

    // === 绘制 SVG ===
    let svg = `<svg class="ticket-graph-svg" width="${svgW}" height="${svgH}" viewBox="0 0 ${svgW} ${svgH}">`;

    // 箭头标记
    svg += `
    <defs>
        <marker id="arrow-dep" markerWidth="8" markerHeight="6" refX="8" refY="3" orient="auto" markerUnits="userSpaceOnUse">
            <path d="M0,0 L8,3 L0,6" fill="#e8a735" />
        </marker>
        <marker id="arrow-parent" markerWidth="8" markerHeight="6" refX="8" refY="3" orient="auto" markerUnits="userSpaceOnUse">
            <path d="M0,0 L8,3 L0,6" fill="#58a6ff" />
        </marker>
    </defs>`;

    // 画边（依赖关系 — 黄色虚线箭头）
    depEdges.forEach(e => {
        const src = positions[e.source];
        const tgt = positions[e.target];
        if (!src || !tgt) return;

        const x1 = src.x + src.w;
        const y1 = src.y + src.h / 2;
        const x2 = tgt.x;
        const y2 = tgt.y + tgt.h / 2;

        // 贝塞尔曲线
        const cx = (x1 + x2) / 2;
        svg += `<path d="M${x1},${y1} C${cx},${y1} ${cx},${y2} ${x2},${y2}"
                  fill="none" stroke="#e8a735" stroke-width="2" stroke-dasharray="6,3"
                  marker-end="url(#arrow-dep)" class="graph-edge graph-edge-dep" />`;

        // 依赖标签
        const mx = (x1 + x2) / 2;
        const my = (y1 + y2) / 2 - 8;
        svg += `<text x="${mx}" y="${my}" class="graph-edge-label" fill="#e8a735">依赖</text>`;
    });

    // 画边（父子关系 — 蓝色实线）
    parentEdges.forEach(e => {
        const src = positions[e.source];
        const tgt = positions[e.target];
        if (!src || !tgt) return;

        const x1 = src.x + 12;
        const y1 = src.y + src.h;
        const x2 = tgt.x;
        const y2 = tgt.y + tgt.h / 2;

        svg += `<path d="M${x1},${y1} L${x1},${y2} L${x2},${y2}"
                  fill="none" stroke="#58a6ff" stroke-width="1.5"
                  marker-end="url(#arrow-parent)" class="graph-edge graph-edge-parent" />`;
    });

    // 画节点
    nodes.forEach(n => {
        const pos = positions[n.id];
        if (!pos) return;
        const isChild = !!n.parent_ticket_id;
        const statusColor = getStatusColor(n.status);
        const shortId = (n.id || '').slice(-6);

        if (isChild) {
            // 子工单：小卡片
            svg += `
            <g class="graph-node graph-node-child" ${controls.click(() => openTicketDrawer(n.id))} style="cursor:pointer;">
                <rect x="${pos.x}" y="${pos.y}" width="${pos.w}" height="${pos.h}"
                      rx="4" fill="var(--bg-card)" stroke="${statusColor}" stroke-width="1" />
                <text x="${pos.x + 8}" y="${pos.y + 18}" class="graph-node-id" fill="var(--text-muted)">#${shortId}</text>
                <text x="${pos.x + 52}" y="${pos.y + 18}" class="graph-node-title-sm">${escHtml(n.title.slice(0, 22))}</text>
                <rect x="${pos.x + pos.w - 48}" y="${pos.y + 6}" width="40" height="16" rx="3"
                      fill="${statusColor}20" stroke="${statusColor}" stroke-width="0.5" />
                <text x="${pos.x + pos.w - 28}" y="${pos.y + 18}" class="graph-node-status-sm" fill="${statusColor}">${escHtml(n.status_label || '')}</text>
            </g>`;
        } else {
            // 父工单：完整卡片
            const priorityLabel = {1:'P1',2:'P2',3:'P3',4:'P4',5:'P5'};
            const pLabel = priorityLabel[n.priority] || 'P3';

            svg += `
            <g class="graph-node" ${controls.click(() => openTicketDrawer(n.id))} style="cursor:pointer;">
                <rect x="${pos.x}" y="${pos.y}" width="${pos.w}" height="${pos.h}"
                      rx="6" fill="var(--bg-card)" stroke="${statusColor}" stroke-width="2" />
                <rect x="${pos.x}" y="${pos.y}" width="4" height="${pos.h}" rx="2" fill="${statusColor}" />
                <text x="${pos.x + 12}" y="${pos.y + 20}" class="graph-node-id" fill="var(--text-muted)">#${shortId}</text>
                <text x="${pos.x + 58}" y="${pos.y + 20}" class="graph-node-priority" fill="var(--text-muted)">${pLabel}</text>
                <text x="${pos.x + 12}" y="${pos.y + 42}" class="graph-node-title">${escHtml(n.title.slice(0, 24))}</text>
                <text x="${pos.x + 12}" y="${pos.y + 60}" class="graph-node-meta" fill="var(--text-muted)">${escHtml(n.module || '')} · ${escHtml(n.assigned_agent || '未分配')}</text>
                <rect x="${pos.x + pos.w - 62}" y="${pos.y + 8}" width="52" height="18" rx="4"
                      fill="${statusColor}20" stroke="${statusColor}" stroke-width="0.5" />
                <text x="${pos.x + pos.w - 36}" y="${pos.y + 21}" class="graph-node-status" fill="${statusColor}">${escHtml(n.status_label || '')}</text>
            </g>`;
        }
    });

    svg += '</svg>';
    controls.mount(container, svg);
}


// ==================== 工单列表（全量工单表格 + 看板视图） ====================

let ticketListViewMode = 'table'; // 'table' | 'board'

function switchTicketListView(mode) {
    ticketListViewMode = mode;
    document.getElementById('viewBtnTable')?.classList.toggle('active', mode === 'table');
    document.getElementById('viewBtnBoard')?.classList.toggle('active', mode === 'board');
    loadTicketList();
}

async function loadTicketList() {
    if (!projectState.currentProjectId) return;
    const content = document.getElementById('ticketListContent');
    if (!content) return;

    const statusFilter = document.getElementById('ticketListStatusFilter')?.value || '';
    const moduleFilter = document.getElementById('ticketListModuleFilter')?.value || '';

    try {
        // 获取所有需求
        const reqData = await api(`/projects/${projectState.currentProjectId}/requirements`);
        const reqs = reqData.requirements || [];

        // 并行获取每个需求的工单
        let allTickets = [];
        const reqMap = {};
        reqs.forEach(r => { reqMap[r.id] = r; });

        const ticketPromises = reqs.map(async r => {
            try {
                const detail = await api(`/projects/${projectState.currentProjectId}/requirements/${r.id}`);
                return (detail.tickets || []).map(t => ({ ...t, req_title: r.title, req_id: r.id }));
            } catch { return []; }
        });

        const results = await Promise.all(ticketPromises);
        results.forEach(tickets => allTickets.push(...tickets));

        // 过滤
        if (statusFilter) {
            allTickets = allTickets.filter(t => toDisplayStatus(t.status) === statusFilter);
        }
        if (moduleFilter) {
            allTickets = allTickets.filter(t => t.module === moduleFilter);
        }

        if (ticketListViewMode === 'board') {
            renderTicketListBoard(content, allTickets);
        } else {
            renderTicketListTable(content, allTickets);
        }
    } catch (e) {
        content.innerHTML = `<div class="empty-state"><p>加载失败: ${escHtml(e.message)}</p></div>`;
    }
}

/** 渲染单个工单表格行 */
function _renderTicketRow(t, isChild, controls) {
    const statusColor = getStatusColor(t.status);
    const priorityLabel = {1:'P1',2:'P2',3:'P3',4:'P4',5:'P5'};
    const pLabel = priorityLabel[t.priority] || `P${t.priority}`;
    const shortId = (t.id || '').slice(-6);
    const childCount = t.child_ticket_count || 0;
    const hasChildren = childCount > 0;
    const childClass = isChild ? ' tl-child-row' : '';
    const parentAttr = isChild ? '' : (hasChildren ? ` data-parent-id="${t.id}"` : '');

    // 标题列：父工单有子工单时显示展开箭头
    const bugLabel = t.type === 'bug' ? '<span class="bug-label">BUG</span>' : '';
    const blockedBadge = t.status === 'blocked'
        ? ' <span class="ticket-status-badge error" title="工单已卡住，点进去看诊断">🚧</span>'
        : '';
    const warnIcon = t.has_error ? '<span class="ticket-status-badge error" title="测试失败或被拒绝">✗</span>'
                   : t.has_warning ? '<span class="ticket-status-badge warning" title="测试有警告">⚠</span>'
                   : '';
    let titleHtml = '';
    if (!isChild && hasChildren) {
        titleHtml = `
            <span class="tl-expand-arrow" ${controls.click((event, node) => { event.stopPropagation(); toggleTicketChildren(t.id, node); })}>▶</span>
            ${bugLabel}<span class="tl-title-text">${escHtml(t.title)}</span>${blockedBadge}${warnIcon}
            <span class="tl-child-count-badge">${childCount}</span>`;
    } else if (isChild) {
        titleHtml = `
            <span class="tl-child-indent">└</span>
            ${bugLabel}<span class="tl-title-text">${escHtml(t.title)}</span>${blockedBadge}${warnIcon}`;
    } else {
        titleHtml = `${bugLabel}<span class="tl-title-text">${escHtml(t.title)}</span>${blockedBadge}${warnIcon}`;
    }
    if (t.description && !isChild) {
        titleHtml += `<span class="tl-title-desc">${escHtml(t.description)}</span>`;
    }

    // 状态下拉选项（精简为 7 个展示状态）
    const allStatuses = [
        { value: 'pending',      label: '○ 待规划' },
        { value: 'in_progress',  label: '● 进行中' },
        { value: 'in_review',    label: '◑ 审核中' },
        { value: 'done',         label: '✓ 已完成' },
        { value: 'blocked',      label: '⊘ 已阻塞' },
        { value: 'cancelled',    label: '⊗ 已取消' },
    ];
    const curDisplay = toDisplayStatus(t.status);
    const statusOptions = allStatuses.map(s =>
        `<option value="${s.value}" ${curDisplay === s.value ? 'selected' : ''}>${s.label}</option>`
    ).join('');

    const rowBlockedCls = t.status === 'blocked' ? ' tl-row-blocked' : '';

    return `
        <tr tabindex="0" aria-haspopup="menu" class="tl-table-row${childClass}${rowBlockedCls}" ${parentAttr} ${controls.bind(ticketMenuEvents(t.project_id, t))}
            ${isChild ? `data-child-of="${t.parent_ticket_id}" style="display:none;"` : ''}>
            <td class="tl-col-id"><span class="tl-id-badge">#${shortId}</span></td>
            <td class="tl-col-title" style="cursor:pointer;" ${controls.click(() => openTicketDrawer(t.id))}>${titleHtml}</td>
            <td class="tl-col-status" ${controls.click(event => event.stopPropagation())}>
                <select class="status-select" ${controls.change((event, node) => updateTicketStatus(t.id, node.value, node))}>
                    ${statusOptions}
                </select>
            </td>
            <td class="tl-col-type"><span class="tag tag-type${t.type === 'bug' ? ' tag-bug' : ''}" style="font-size:11px;">${escHtml(t.type || 'feature')}</span></td>
            <td class="tl-col-module">${escHtml(t.module || '-')}</td>
            <td class="tl-col-agent">${t.assigned_agent ? `<span class="tag tag-agent" style="font-size:11px;">${escHtml(t.assigned_agent)}</span>` : '<span style="color:var(--text-muted);">未分配</span>'}</td>
            <td class="tl-col-priority"><span class="tag tag-priority-${t.priority}" style="font-size:11px;">${pLabel}</span></td>
            <td class="tl-col-req"><span class="tl-req-link" ${controls.click(event => { event.stopPropagation(); openPipeline(t.req_id); })}>${escHtml(t.req_title || '-')}</span></td>
            <td class="tl-col-time">${formatDateTime(t.created_at)}</td>
        </tr>`;
}

/** 展开/收起子工单 */
function toggleTicketChildren(parentId, arrowEl) {
    const rows = document.querySelectorAll(`tr[data-child-of="${parentId}"]`);
    const isExpanded = arrowEl.classList.contains('expanded');
    rows.forEach(r => r.style.display = isExpanded ? 'none' : '');
    arrowEl.classList.toggle('expanded', !isExpanded);
    arrowEl.textContent = isExpanded ? '▶' : '▼';
}

/** 渲染 TAPD 风格工单列表表格（支持父子工单折叠） */
function renderTicketListTable(container, tickets) {
    const controls = createRenderActions();
    if (tickets.length === 0) {
        container.innerHTML = `<div class="empty-state"><div class="emoji">🎫</div><p>暂无工单</p></div>`;
        return;
    }

    // 分离父工单和子工单
    const parentTickets = tickets.filter(t => !t.parent_ticket_id);
    const childMap = {}; // parentId -> [children]
    tickets.forEach(t => {
        if (t.parent_ticket_id) {
            if (!childMap[t.parent_ticket_id]) childMap[t.parent_ticket_id] = [];
            childMap[t.parent_ticket_id].push(t);
        }
    });

    const parentCount = parentTickets.length;
    const childCount = tickets.length - parentCount;

    let html = `
    <div class="tl-table-header">
        <span class="tl-table-summary">全部工单 <span class="tl-table-count">(${parentCount}${childCount > 0 ? ` + ${childCount} 子工单` : ''})</span></span>
    </div>
    <table class="tl-table">
        <thead>
            <tr>
                <th class="tl-col-id" style="width:80px;">ID</th>
                <th class="tl-col-title">标题</th>
                <th class="tl-col-status" style="width:110px;">状态</th>
                <th class="tl-col-type" style="width:70px;">类型</th>
                <th class="tl-col-module" style="width:80px;">模块</th>
                <th class="tl-col-agent" style="width:120px;">负责 Agent</th>
                <th class="tl-col-priority" style="width:60px;">优先级</th>
                <th class="tl-col-req" style="width:160px;">所属需求</th>
                <th class="tl-col-time" style="width:140px;">创建时间</th>
            </tr>
        </thead>
        <tbody>`;

    // 渲染父工单 + 紧跟其子工单
    parentTickets.forEach(t => {
        html += _renderTicketRow(t, false, controls);
        const children = childMap[t.id] || [];
        children.forEach(child => {
            html += _renderTicketRow(child, true, controls);
        });
    });

    html += '</tbody></table>';
    controls.mount(container, html);
}

/** 渲染工单列表的看板视图（简化版，按状态分列） */
function renderTicketListBoard(container, tickets) {
    const controls = createRenderActions();
    if (tickets.length === 0) {
        container.innerHTML = `<div class="empty-state"><div class="emoji">📌</div><p>暂无工单</p></div>`;
        return;
    }

    // 按状态分组
    const statusGroups = {
        pending: { label: '待启动', color: 'var(--text-muted)', tickets: [] },
        in_progress: { label: '进行中', color: 'var(--info)', tickets: [] },
        blocked: { label: '🚧 已卡住', color: 'var(--error)', tickets: [] },
        review: { label: '待审查', color: 'var(--warning)', tickets: [] },
        testing: { label: '测试中', color: 'var(--accent)', tickets: [] },
        done: { label: '已完成', color: 'var(--success)', tickets: [] },
    };

    // 看板只展示父工单（子工单在父工单详情中查看）
    const parentOnly = tickets.filter(t => !t.parent_ticket_id);
    parentOnly.forEach(t => {
        const ds = toDisplayStatus(t.status);
        if (ds === 'blocked')     statusGroups.blocked.tickets.push(t);
        else if (ds === 'in_progress') statusGroups.in_progress.tickets.push(t);
        else if (ds === 'in_review')   statusGroups.review.tickets.push(t);
        else if (ds === 'done')        statusGroups.done.tickets.push(t);
        else if (ds === 'cancelled')   statusGroups.done.tickets.push(t);
        else                           statusGroups.pending.tickets.push(t);
    });

    let html = '<div class="tl-board">';
    for (const [key, group] of Object.entries(statusGroups)) {
        html += `
        <div class="tl-board-column">
            <div class="tl-board-col-header">
                <span class="tl-board-col-dot" style="background:${group.color};"></span>
                <span class="tl-board-col-title">${group.label}</span>
                <span class="tl-board-col-count">${group.tickets.length}</span>
            </div>
            <div class="tl-board-col-body">`;

        if (group.tickets.length === 0) {
            html += '<div style="padding:16px; text-align:center; color:var(--text-muted); font-size:12px;">暂无</div>';
        } else {
            group.tickets.forEach(t => {
                const pLabel = {1:'P1',2:'P2',3:'P3',4:'P4',5:'P5'}[t.priority] || `P${t.priority}`;
                html += `
                <div tabindex="0" aria-haspopup="menu" class="tl-board-card${t.type === 'bug' ? ' bug-ticket' : ''}" ${controls.bind({...ticketMenuEvents(t.project_id, t), click: () => openTicketDrawer(t.id)})}>
                    <div class="tl-board-card-title">${t.type === 'bug' ? '<span class="bug-label">BUG</span>' : ''}${escHtml(t.title)}${t.has_error ? ' <span class="ticket-status-badge error" title="测试失败或被拒绝">✗</span>' : t.has_warning ? ' <span class="ticket-status-badge warning" title="测试有警告">⚠</span>' : ''}</div>
                    <div class="tl-board-card-meta">
                        <span class="tag tag-priority-${t.priority}" style="font-size:10px;">${pLabel}</span>
                        ${t.module ? `<span class="tag tag-module" style="font-size:10px;">${escHtml(t.module)}</span>` : ''}
                        ${t.assigned_agent ? `<span class="tag tag-agent" style="font-size:10px;">${escHtml(t.assigned_agent)}</span>` : ''}
                    </div>
                    <div class="tl-board-card-req">${escHtml(t.req_title || '')}</div>
                </div>`;
            });
        }

        html += '</div></div>';
    }
    html += '</div>';
    controls.mount(container, html);
}

export {
    loadRequirements,
    loadTicketGraph,
    loadTicketList,
    showCreateRequirementModal,
    submitRequirement,
    switchTicketListView,
};
