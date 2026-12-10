import { showToast, STATUS_LABELS } from './agents.js';
import { api } from './api.js';
import { uiNode } from './dom/list-controls.js';
import { projectState } from './state.js';
import { switchTab } from './navigation.js';
import { canvasReturnBreadcrumb } from './project-canvas.js';

let onChange;

const button = (text, run, primary = false) => {
    const el = uiNode('button', primary ? 'btn btn-primary btn-sm' : 'btn btn-sm', text);
    el.type = 'button';
    el.addEventListener('click', run);
    return el;
};

async function openSelection(pid, ticket, restore, canvasOrigin = null, originTitle = '') {
    if (!pid || projectState.currentProjectId !== pid) return;
    document.getElementById('ticketTrashDialog')?.close();
    const dialog = uiNode('dialog', 'ticket-trash-dialog');
    dialog.id = 'ticketTrashDialog';
    const title = uiNode('h3', '', restore ? '工单回收站' : '删除工单');
    title.id = 'ticketTrashHeading';
    dialog.setAttribute('aria-labelledby', title.id);
    const hint = uiNode('p', '', restore ? '选中的工单将恢复到删除前的状态；待规划工单可能继续执行。'
        : '移入回收站后，工单会从看板移除，保留历史记录和项目文件。');
    const list = uiNode('div', 'ticket-trash-list');
    const msg = uiNode('p', 'ticket-trash-message', '正在读取工单…');
    msg.setAttribute('role', 'status');
    msg.setAttribute('aria-live', 'polite');
    const message = (text, kind = '') => {
        msg.textContent = text;
        msg.dataset.kind = kind;
    };
    const selected = new Set(ticket ? [ticket.id] : []);
    const byId = new Map(), checks = new Map();
    const more = uiNode('details', '');
    const addRelated = button('', () => {
        for (const id of missingIds()) {
            selected.add(id);
            checks.get(id).checked = true;
        }
        more.open = true;
        update();
    });
    addRelated.hidden = true;
    function missingIds() {
        const all = new Set(selected);
        // Set 遍历也访问新增元素，覆盖多级依赖；已访问的节点不会重复。
        for (const id of all) {
            for (const next of byId.get(id)?.requires || []) if (byId.has(next)) all.add(next);
        }
        return [...all].filter(id => !selected.has(id));
    }
    const footer = uiNode('div', 'ticket-trash-footer');
    const cancel = button('关闭', () => dialog.close());
    const send = button('', async () => {
        if (send.disabled || !selected.size || projectState.currentProjectId !== pid) return;
        const ids = [...selected];
        send.disabled = true;
        send.textContent = restore ? '正在恢复…' : '正在移入…';
        addRelated.hidden = true;
        list.inert = true;
        try {
            await api(`/projects/${encodeURIComponent(pid)}/ticket-trash${restore ? '/restore' : ''}`, {
                method: 'POST', body: {ticket_ids: ids},
            });
        } catch (e) {
            list.inert = false;
            update();
            message(`${restore ? '未恢复' : '未移入回收站'}：${e.message}`, 'error');
            return;
        }
        dialog.close();
        if (projectState.currentProjectId === pid) {
            showToast(restore ? `已恢复 ${ids.length} 张工单` : `已将 ${ids.length} 张工单移入回收站`, 'success');
            onChange?.(ids, restore);
        }
    }, true);
    const update = () => {
        const missing = missingIds(), blockers = [...selected].filter(id => byId.get(id)?.blocked_reason);
        send.disabled = !selected.size || !!missing.length || !!blockers.length || selected.size > 200;
        send.textContent = (restore ? '恢复' : '移入回收站') + (selected.size ? `（${selected.size}）` : '');
        addRelated.hidden = !missing.length;
        addRelated.textContent = `补选关联工单（${missing.length}）`;
        const reasons = blockers.map(id => `「${byId.get(id).title}」：${byId.get(id).blocked_reason}`);
        if (missing.length) {
            const names = missing.slice(0, 3).map(id => `「${byId.get(id).title}」`).join('、');
            reasons.push(`还需选择 ${missing.length} 张关联工单：${names}${missing.length > 3 ? '等' : ''}。`);
        }
        if (selected.size > 200) reasons.push('单次最多处理 200 张工单。');
        if (reasons.length) message(reasons.join('\n'), 'warning');
        else if ([...selected].some(id => byId.get(id)?.tracking_lost))
            message('所选工单有生成任务中断了本地跟踪，云端结果未知。移入回收站不会取消或重试云端任务。', 'info');
        else message(!byId.size && restore ? '回收站为空。' : '');
    };
    send.textContent = restore ? '恢复' : '移入回收站';
    send.disabled = true;
    footer.append(addRelated, cancel, send);
    if (canvasOrigin?.camera) dialog.append(canvasReturnBreadcrumb(canvasOrigin, originTitle, () => dialog.close()));
    dialog.append(title, hint, list, msg, footer);
    dialog.addEventListener('close', () => dialog.remove(), {once: true});
    document.body.append(dialog);
    dialog.showModal();
    try {
        const result = await api(`/projects/${encodeURIComponent(pid)}/ticket-trash${restore ? '' : '?candidates=true'}`);
        if (!dialog.open || projectState.currentProjectId !== pid) { dialog.close(); return; }
        const rows = result.tickets;
        if (ticket && !rows.some(r => r.id === ticket.id)) {
            message('这张工单已不在看板上，请刷新。', 'warning');
            return;
        }
        more.append(uiNode('summary', '', '一并选择其他工单'));
        for (const row of rows) {
            byId.set(row.id, row);
            const label = uiNode('label', 'ticket-trash-row');
            const check = document.createElement('input');
            check.type = 'checkbox';
            checks.set(row.id, check);
            check.checked = selected.has(row.id);
            check.addEventListener('change', () => {
                if (check.checked) selected.add(row.id); else selected.delete(row.id);
                update();
            });
            const state = restore ? row.previous_status : row.status;
            label.title = row.id;
            label.append(check, uiNode('span', '', row.title),
                uiNode('small', '', `#${row.id.slice(-6)} · ${STATUS_LABELS[state] || state || ''}`));
            if (restore) {
                const entry = uiNode('div', 'canvas-trash-entry');
                entry.dataset.ticketId = row.id;
                const locate = button('定位到画布', () => {
                    if (projectState.currentProjectId !== pid) return;
                    dialog.close();
                    switchTab('canvas', row.id === canvasOrigin?.tid ? canvasOrigin : {pid, tid:row.id, history:true});
                });
                entry.append(label, locate);list.append(entry);
                if (row.id === canvasOrigin?.tid) entry.classList.add('canvas-located');
            } else (row.id === ticket.id ? list : more).append(label);
        }
        if (!restore && rows.length > 1) list.append(more);
        update();
        if (canvasOrigin) {
            const target=list.querySelector('.canvas-located');
            if (target) {target.scrollIntoView({block:'nearest'});target.querySelector('button')?.focus({preventScroll:true})}
            else message('此工单已不在回收站，请刷新画布。','warning');
        }
    } catch (e) {
        message(e.message, 'error');
    }
}

function showMenu(event, anchor, pid, ticket) {
    event.preventDefault();
    event.stopPropagation();
    if (!pid || projectState.currentProjectId !== pid) return;
    document.getElementById('ticketContextMenu')?.remove();
    const menu = uiNode('div', 'chat-bubble-ctx-menu ticket-context-menu');
    menu.id = 'ticketContextMenu';
    menu.setAttribute('role', 'menu');
    menu.setAttribute('aria-label', '工单操作');
    menu.popover = 'auto';
    const item = button('删除工单…', () => {
        menu.hidePopover();
        openSelection(pid, ticket, false);
    });
    item.className = 'chat-bubble-ctx-item';
    item.setAttribute('role', 'menuitem');
    menu.append(item);
    document.body.append(menu);
    menu.addEventListener('toggle', e => { if (e.newState === 'closed') menu.remove(); });
    menu.showPopover();
    const rect = anchor.getBoundingClientRect();
    const x = event.clientX || rect.left, y = event.clientY || rect.top;
    menu.style.left = Math.max(4, Math.min(x, innerWidth - menu.offsetWidth - 4)) + 'px';
    menu.style.top = Math.max(4, Math.min(y, innerHeight - menu.offsetHeight - 4)) + 'px';
    item.focus();
}

export function ticketMenuEvents(pid, ticket) {
    const open = (e, anchor) => showMenu(e, anchor, pid, ticket);
    return {contextmenu: open, keydown: (e, anchor) => {
        if (e.key === 'ContextMenu' || (e.key === 'F10' && e.shiftKey)) open(e, anchor);
    }};
}

export function initTicketTrash(refresh) {
    onChange = refresh;
    for (const el of document.querySelectorAll('.open-ticket-trash')) {
        el.addEventListener('click', () => openSelection(projectState.currentProjectId, null, true));
    }
}

export function locateHistoricalTicket(pid, origin, title) {return openSelection(pid, null, true, origin, title)}
