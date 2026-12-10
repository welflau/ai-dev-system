// Keep the drag bounds aligned with the CSS widths, which also clamp saved preferences on resize.
// getBounds overrides the default bounds (and minPixels) for handles whose limits are not window-relative.
function bindSidePanelResizer(handle, panel, minPixels, onResize, onCommit = () => {}, getBounds = null) {
    if (!handle || !panel) return;

    const bounds = () => getBounds ? getBounds()
        : ({ min: Math.min(minPixels, Math.floor(window.innerWidth / 2)), max: Math.floor(window.innerWidth * 2 / 3) });
    const panelWidth = () => Math.round(panel.getBoundingClientRect().width);
    let drag;

    function updateAria() {
        const width = panelWidth();
        if (!width) return;
        const { min, max } = bounds();
        handle.setAttribute('aria-valuemin', String(min));
        handle.setAttribute('aria-valuemax', String(max));
        handle.setAttribute('aria-valuenow', String(Math.max(min, Math.min(max, width))));
    }

    function resize(width) {
        const { min, max } = bounds();
        const clamped = Math.max(min, Math.min(max, Math.round(width)));
        onResize(clamped);
    }

    function finish() {
        if (!drag) return;
        const { id, changed } = drag;
        drag = null;
        if (handle.hasPointerCapture(id)) handle.releasePointerCapture(id);
        handle.classList.remove('dragging');
        document.body.classList.remove('side-panel-resizing');
        if (changed) onCommit();
    }

    handle.addEventListener('pointerdown', event => {
        if (drag || !event.isPrimary || event.button !== 0) return;
        event.preventDefault();
        drag = { id: event.pointerId, x: event.clientX, width: panelWidth(), changed: false };
        handle.setPointerCapture(event.pointerId);
        handle.classList.add('dragging');
        document.body.classList.add('side-panel-resizing');
    });
    document.addEventListener('pointermove', event => {
        if (drag?.id !== event.pointerId || (!drag.changed && event.clientX === drag.x)) return;
        drag.changed = true;
        resize(drag.width + drag.x - event.clientX);
    });
    const finishPointer = event => { if (drag?.id === event.pointerId) finish(); };
    for (const type of ['pointerup', 'pointercancel']) {
        document.addEventListener(type, finishPointer);
    }
    handle.addEventListener('lostpointercapture', finishPointer);
    window.addEventListener('blur', finish);

    handle.addEventListener('keydown', event => {
        if (drag) return;
        const { min, max } = bounds();
        const width = panelWidth();
        const step = event.shiftKey ? 64 : 16;
        const sizes = { ArrowLeft: width + step, ArrowRight: width - step, Home: min, End: max };
        if (!Object.hasOwn(sizes, event.key)) return;
        event.preventDefault();
        resize(sizes[event.key]);
        onCommit();
    });

    new ResizeObserver(updateAria).observe(panel);
}

export { bindSidePanelResizer };
