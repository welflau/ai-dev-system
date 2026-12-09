/** 首页静态按钮按名字绑定；聊天正文或后插入的 HTML 无法注册自己的命令。 */
export function bindStaticActions(root, handlers) {
    const bound = new WeakMap();
    for (const control of root.querySelectorAll('[data-ui-action]')) {
        const handler = handlers.get(control.dataset.uiAction);
        if (typeof handler !== 'function') throw Error('未登记的控件：' + control.dataset.uiAction);
        const args = control.hasAttribute('data-ui-args') ? JSON.parse(control.dataset.uiArgs) :
            control.hasAttribute('data-ui-arg') ? [control.dataset.uiArg] : [];
        bound.set(control, event => {
            if (control.hasAttribute('data-ui-stop')) event.stopPropagation();
            handler(...args);
        });
    }
    root.addEventListener('click', event => {
        for (const control of event.composedPath()) {
            if (!control.disabled) bound.get(control)?.(event);
            if (event.cancelBubble || control === root) break;
        }
    });
}
