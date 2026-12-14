const MIN_TURNS = 3;
const PANELS = '#chatMessages, #groupChatMessages';

function collectTurns(messages) {
    const turns = [];
    for (const message of messages.children) {
        if (message.matches('.chat-msg.user')) {
            turns.push({ question: message, replies: [] });
        } else if (turns.length && message.matches('.chat-msg.assistant') && message.id !== 'chatTyping') {
            turns.at(-1).replies.push(message);
        }
    }
    return turns;
}

function excerpt(message, limit) {
    const bubble = message.querySelector('.chat-msg-bubble');
    const content = (bubble?.innerText || '').replace(/\s+/g, ' ').trim();
    if (content.length > limit) return content.slice(0, limit).trimEnd() + '…';
    return content || (message.querySelector('.chat-msg-content img') ? '［图片］' : '');
}

function mountTurnNav(messages) {
    const host = messages.parentElement;
    const overlay = document.createElement('div');
    overlay.className = 'chat-turn-overlay';
    const rail = document.createElement('nav');
    rail.className = 'chat-turn-rail';
    rail.setAttribute('aria-label', '问答快捷导航');
    const preview = document.createElement('button');
    preview.type = 'button';
    preview.className = 'chat-turn-preview';
    // The marker already provides the same action in the keyboard tab order.
    preview.tabIndex = -1;
    preview.hidden = true;

    const details = document.createElement('span');
    details.id = `turn-preview-${messages.id}`;
    const question = document.createElement('span');
    question.className = 'chat-turn-question';
    const answer = document.createElement('span');
    answer.className = 'chat-turn-answer';
    const meta = document.createElement('span');
    meta.className = 'chat-turn-meta';
    details.append(question, answer, meta);
    preview.append(details);
    overlay.append(rail, preview);
    host.append(overlay);
    overlay.hidden = true;

    let turns = [];
    let buttons = [];
    let active = -1;
    let hovered = null;
    let focused = null;
    let shown = null;
    let jump = null;
    let frame = 0;
    const indexOf = button => button ? Number(button.dataset.turnIndex) : -1;

    function hidePreview() {
        shown?.removeAttribute('aria-describedby');
        shown?.classList.remove('is-previewed');
        shown = null;
        preview.hidden = true;
    }

    function updatePreview() {
        const button = hovered || focused;
        const index = indexOf(button);
        const turn = turns[index];
        if (overlay.hidden || !turn || (!hovered && !button.matches(':focus-visible'))) return hidePreview();

        const bounds = messages.getBoundingClientRect();
        const railRect = rail.getBoundingClientRect();
        const marker = button.getBoundingClientRect();
        if (marker.bottom <= railRect.top || marker.top >= railRect.bottom) return hidePreview();

        question.textContent = excerpt(turn.question, 180) || '用户消息';
        answer.textContent = '';
        for (const reply of turn.replies) {
            answer.textContent = excerpt(reply, 240);
            if (answer.textContent) break;
        }
        answer.textContent ||= '暂无回复摘要';

        const elapsed = turn.replies.find(reply => Number(reply.dataset.turnElapsedMs) > 0)?.dataset.turnElapsedMs;
        const seconds = elapsed && Number(elapsed) / 1000;
        const duration = seconds ? (seconds < 60 ? `${seconds.toFixed(1)} 秒` : `${Math.floor(seconds / 60)} 分 ${Math.floor(seconds % 60)} 秒`) : '';
        meta.textContent = `${index + 1} / ${turns.length}${duration ? ` · 用时 ${duration}` : ''}`;

        if (shown !== button) {
            hidePreview();
            shown = button;
            button.setAttribute('aria-describedby', details.id);
            button.classList.add('is-previewed');
            preview.setAttribute('aria-label', button.getAttribute('aria-label'));
            preview.setAttribute('aria-describedby', details.id);
        }
        preview.style.width = `${Math.min(320, bounds.right - railRect.right - 14)}px`;
        preview.hidden = false;
        const origin = host.getBoundingClientRect();
        preview.style.left = `calc(${railRect.right - origin.left - host.clientLeft}px + var(--chat-turn-preview-gap))`;
        const top = Math.max(bounds.top + 6, Math.min(
            marker.top + (marker.height - preview.offsetHeight) / 2,
            bounds.bottom - preview.offsetHeight - 6,
        ));
        preview.style.top = `${top - origin.top - host.clientTop}px`;
    }

    function setActive(index) {
        if (active === index) return;
        buttons[active]?.removeAttribute('aria-current');
        active = index;
        const button = buttons[index];
        if (!button) return;
        button.setAttribute('aria-current', 'step');
        if (!hovered && !focused?.matches(':focus-visible')) {
            const start = button.offsetTop;
            const end = start + button.offsetHeight;
            if (start < rail.scrollTop) rail.scrollTop = start;
            if (end > rail.scrollTop + rail.clientHeight) rail.scrollTop = end - rail.clientHeight;
        }
    }

    function refreshViewport() {
        frame = 0;
        const bounds = messages.getBoundingClientRect();
        const visible = turns.length >= MIN_TURNS && bounds.width >= 200 && bounds.height >= 80;
        messages.classList.toggle('has-chat-turn-nav', visible);
        overlay.hidden = !visible;
        if (!visible) {
            hovered = focused = null;
            hidePreview();
            return;
        }

        const origin = host.getBoundingClientRect();
        rail.style.left = `${bounds.left - origin.left - host.clientLeft + 3}px`;
        rail.style.top = `${bounds.top - origin.top - host.clientTop + 6}px`;
        rail.style.height = `${bounds.height - 12}px`;
        if (jump && Math.abs(messages.scrollTop - jump.top) <= 1) {
            setActive(turns.findIndex(turn => turn.question === jump.question));
        } else {
            jump = null;
            if (messages.scrollTop > 0 && messages.scrollHeight - messages.scrollTop - messages.clientHeight <= 2) {
                setActive(turns.length - 1);
            } else {
                const guideY = bounds.top + Math.min(bounds.height * 0.18, 88);
                let start = 0;
                let end = turns.length;
                while (start < end) {
                    const middle = (start + end) >> 1;
                    if (turns[middle].question.getBoundingClientRect().top <= guideY) start = middle + 1;
                    else end = middle;
                }
                setActive(Math.max(0, start - 1));
            }
        }
        updatePreview();
    }

    function schedule() {
        if (!frame) frame = requestAnimationFrame(refreshViewport);
    }

    function refreshTurns() {
        const next = collectTurns(messages);
        const sameAnchors = next.length === turns.length && next.every((turn, i) => turn.question === turns[i].question);
        turns = next;
        if (!sameAnchors) {
            hovered = focused = jump = null;
            hidePreview();
            active = -1;
            buttons = turns.length < MIN_TURNS ? [] : turns.map((_, i) => {
                const button = document.createElement('button');
                button.type = 'button';
                button.className = 'chat-turn-marker';
                button.dataset.turnIndex = i;
                button.setAttribute('aria-label', `跳转到第 ${i + 1} 轮问答（共 ${turns.length} 轮）`);
                return button;
            });
            rail.replaceChildren(...buttons);
        }
        schedule();
    }

    function jumpTo(button) {
        const turn = turns[indexOf(button)];
        if (!turn) return;
        const top = turn.question.getBoundingClientRect().top - messages.getBoundingClientRect().top;
        const target = Math.max(0, Math.min(messages.scrollHeight - messages.clientHeight, messages.scrollTop + top - 12));
        messages.scrollTo({ top: target, behavior: 'instant' });
        jump = { question: turn.question, top: messages.scrollTop };
        setActive(indexOf(button));
    }

    const marker = event => event.target.closest('.chat-turn-marker');
    rail.addEventListener('click', event => jumpTo(marker(event)));
    rail.addEventListener('pointerover', event => {
        if (event.pointerType === 'touch') return;
        hovered = marker(event);
        updatePreview();
    });
    rail.addEventListener('pointerleave', event => {
        if (preview.contains(event.relatedTarget)) return;
        hovered = null;
        updatePreview();
    });
    preview.addEventListener('pointerenter', event => {
        if (event.pointerType !== 'touch') hovered = shown;
    });
    preview.addEventListener('pointerleave', () => {
        hovered = null;
        updatePreview();
    });
    preview.addEventListener('click', () => {
        const button = shown;
        if (!button) return;
        jumpTo(button);
        if (document.activeElement === preview) button.focus({ preventScroll: true });
        hovered = focused = null;
        hidePreview();
    });
    rail.addEventListener('focusin', event => {
        focused = marker(event);
        updatePreview();
    });
    rail.addEventListener('focusout', () => {
        focused = null;
        updatePreview();
    });
    rail.addEventListener('keydown', event => {
        const index = indexOf(marker(event));
        if (index < 0) return;
        if (event.key === 'Escape') {
            hovered = focused = null;
            hidePreview();
            return;
        }
        const next = { ArrowUp: index - 1, ArrowDown: index + 1, Home: 0, End: buttons.length - 1 }[event.key];
        if (next === undefined) return;
        event.preventDefault();
        buttons[Math.max(0, Math.min(buttons.length - 1, next))]?.focus();
    });
    rail.addEventListener('scroll', updatePreview, { passive: true });
    messages.addEventListener('scroll', schedule, { passive: true });

    // History replacement and new bubbles change the index. Streamed text stays inside its bubble.
    const changes = new MutationObserver(refreshTurns);
    changes.observe(messages, { childList: true });
    const resize = new ResizeObserver(schedule);
    resize.observe(messages);
    resize.observe(host);
    refreshTurns();

    return () => {
        changes.disconnect();
        resize.disconnect();
        if (frame) cancelAnimationFrame(frame);
        messages.removeEventListener('scroll', schedule);
        messages.classList.remove('has-chat-turn-nav');
        overlay.remove();
    };
}

export function initChatTurnNav() {
    document.querySelectorAll(PANELS).forEach(mountTurnNav);
    const split = document.getElementById('chatSplitContainer');
    if (!split) return;
    const panes = new Map();
    const sync = () => {
        const messages = new Set(split.querySelectorAll(':scope > .chat-split-pane > .chat-messages'));
        for (const [container, dispose] of panes) {
            if (messages.has(container)) continue;
            dispose();
            panes.delete(container);
        }
        for (const container of messages) {
            if (!panes.has(container)) panes.set(container, mountTurnNav(container));
        }
    };
    new MutationObserver(sync).observe(split, { childList: true });
    sync();
}
