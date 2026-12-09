function setTracePanelOpen(panel, open) {
    panel.classList.toggle('crp-collapsed', !open);
    panel.querySelector(':scope > .crp-rounds-header').setAttribute('aria-expanded', String(open));
}

function setTraceRoundOpen(round, open) {
    if (!round) return;
    round.classList.toggle('crp-round-expanded', open);
    round.querySelector(':scope > .crp-round-header').setAttribute('aria-expanded', String(open));
}

function tracePanelHeader(controls, summary, open = false) {
    return `<button type="button" class="crp-rounds-header" aria-expanded="${open}" ${controls.click((_event, node) => {
        setTracePanelOpen(node.parentElement, node.getAttribute('aria-expanded') !== 'true');
    })}>
        <span class="crp-rounds-icon" aria-hidden="true">✦</span>
        <span class="crp-rounds-heading">思考与执行</span>
        <span class="crp-rounds-title">${summary}</span>
        <span class="crp-rounds-toggle crp-chevron" aria-hidden="true"></span>
    </button>`;
}

// previewHtml is escaped by the history renderer; live previews are set with textContent.
function traceRoundHeader(controls, round, { previewHtml = '', placeholder = false, open = false, empty = false } = {}) {
    const label = Number.isInteger(round) ? `第 ${round} 轮` : '执行记录';
    return `<button type="button" class="crp-round-header" aria-expanded="${open}" ${empty ? 'disabled' : controls.click((_event, node) => {
        setTraceRoundOpen(node.parentElement, node.getAttribute('aria-expanded') !== 'true');
    })}>
        <span class="crp-round-badge"><span class="crp-round-dot" aria-hidden="true"></span>${label}</span>
        <span class="crp-round-reasoning${placeholder ? ' crp-round-reasoning-placeholder' : ''}${previewHtml ? '' : ' crp-reasoning-hidden'}">${previewHtml}</span>
        ${empty ? '' : '<span class="crp-round-chevron crp-chevron" aria-hidden="true"></span>'}
    </button>`;
}

// Group only consecutive tool steps; reasoning and round boundaries keep their order.
const labels = {
    command: ['›_', '运行命令', '运行了命令'],
    edit: ['±', '编辑文件', '编辑了文件'],
    read: ['▤', '读取文件', '读取了文件'],
    search: ['⌕', '搜索', '进行了搜索'],
    tool: ['◇', '调用工具', '调用了工具'],
};
const names = {
    command: new Set(['shell', 'bash', 'powershell', 'terminal', 'run_command', 'execute_command', 'exec_command', 'run_terminal_cmd', 'runterminalcommand', 'terminalexec']),
    edit: new Set(['edit', 'multiedit', 'write', 'str_replace', 'write_file', 'edit_file', 'create_file', 'apply_patch', 'applypatch', 'replace', 'replace_in_file', 'delete_file', 'move_file']),
    read: new Set(['read', 'read_file', 'readfile', 'read_files', 'read_local_file', 'git_read_file', 'view', 'view_file', 'list_directory', 'ls']),
    search: new Set(['search', 'grep', 'glob', 'web_search', 'search_knowledge', 'search_ticket_history', 'search_code', 'rg', 'grep_search', 'file_search', 'toolsearch']),
};

const shortName = tool => String(tool || '').trim().toLowerCase().split(/__|\./).at(-1);

function activityKind(tool, input) {
    let name = shortName(tool);
    if (['deferexecutetool', 'defer_execute_tool'].includes(name)) {
        name = shortName(input?.toolName || input?.tool_name);
    }
    return Object.keys(names).find(kind => names[kind].has(name)) || 'tool';
}

function decorateToolStep(step, tool, input) {
    const kind = activityKind(tool, input);
    step.dataset.activityKind = kind;
    if (kind !== 'tool') {
        const label = step.querySelector('.ctp-step-label');
        if (label && /^(?:🔧 )/.test(label.textContent)) {
            label.textContent = labels[kind][1];
            label.title = String(tool || '');
        }
    }
}

function refreshActivityGroup(group) {
    if (!group) return;
    const counts = new Map();
    let running = 0;
    let failed = 0;
    let unfinished = 0;
    for (const step of group.lastElementChild.children) {
        const kind = step.dataset.activityKind || 'tool';
        counts.set(kind, (counts.get(kind) || 0) + 1);
        if (step.classList.contains('ctp-step-running')) running++;
        if (step.classList.contains('ctp-step-error')) failed++;
        if (step.classList.contains('ctp-step-incomplete')) unfinished++;
    }
    const title = [...counts].map(([kind, n]) =>
        `${labels[kind][running ? 1 : 2]}${n > 1 ? ` ×${n}` : ''}`).join(' · ');
    const summary = group.firstElementChild;
    summary.querySelector('.chat-activity-icon').textContent = counts.size === 1 ? labels[counts.keys().next().value][0] : '↕';
    summary.querySelector('.chat-activity-label').textContent = title;
    summary.querySelector('.chat-activity-status').textContent = [
        running && `${running} 执行中`, failed && `${failed} 失败`, unfinished && `${unfinished} 未确认`,
    ].filter(Boolean).join(' · ');
    group.classList.toggle('chat-activity-running', running > 0);
    group.classList.toggle('chat-activity-error', failed > 0);
}

function appendToolStep(body, step, before = null) {
    let group = before ? before.previousElementSibling : body.lastElementChild;
    if (!group?.classList.contains('chat-activity-group')) {
        group = document.createElement('details');
        group.className = 'chat-activity-group';
        group.innerHTML = `<summary><span class="chat-activity-icon" aria-hidden="true"></span>
            <span class="chat-activity-summary"><span class="chat-activity-label"></span><span class="chat-activity-status"></span></span>
            <span class="crp-chevron" aria-hidden="true"></span></summary>
            <div class="chat-activity-steps"></div>`;
        body.insertBefore(group, before);
    }
    group.lastElementChild.appendChild(step);
    refreshActivityGroup(group);
}

function groupSavedToolSteps(panel) {
    for (const body of panel?.querySelectorAll('.crp-round-body') || []) {
        // Keep existing output and jump controls attached to their original nodes.
        for (const step of [...body.children]) {
            if (!step.matches('.ctp-step[data-tool]')) continue;
            decorateToolStep(step, step.dataset.tool);
            appendToolStep(body, step, step);
        }
    }
}

function toolFailed(step) {
    if (step.error || step.success === false) return true;
    if (typeof step.summary === 'string' && /^(?:错误:|\[CLI错误\]|工具执行失败)/.test(step.summary)) return true;
    if (typeof step.result === 'string' && /^(?:\[CLI错误\]|工具执行失败)/.test(step.result)) return true;
    try {
        const value = typeof step.result === 'string' ? JSON.parse(step.result) : step.result;
        return value?.success === false || value?.is_error === true ||
            (typeof value?.exit_code === 'number' && value.exit_code !== 0);
    } catch { return false; }
}

function settleUnconfirmedTools(panel) {
    for (const step of panel.querySelectorAll('.ctp-step-running')) {
        step.classList.replace('ctp-step-running', 'ctp-step-incomplete');
        const status = step.querySelector('.ctp-step-status');
        if (status) status.textContent = '未收到结果';
        refreshActivityGroup(step.closest('.chat-activity-group'));
    }
}

function toolResultToggle(controls, hidden = false) {
    return `<button class="ctp-result-toggle" type="button" aria-label="查看工具结果" aria-expanded="false"${hidden ? ' style="display:none"' : ''} ${controls.click((_event, node) => {
        const open = node.closest('.ctp-step').classList.toggle('ctp-step-expanded');
        node.setAttribute('aria-expanded', String(open));
    })}>结果<span class="crp-chevron" aria-hidden="true"></span></button>`;
}

export {
    appendToolStep, decorateToolStep, groupSavedToolSteps, refreshActivityGroup, settleUnconfirmedTools,
    toolFailed, toolResultToggle, tracePanelHeader, traceRoundHeader, setTracePanelOpen, setTraceRoundOpen,
};
