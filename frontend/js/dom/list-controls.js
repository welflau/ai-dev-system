// 用真实节点记录本组件创建的控件。显示文本和 data 属性均不决定执行哪个函数。
function uiNode(tag, className = '', text) {
    const node = document.createElement(tag);
    node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

function createListControls() {
    const actions = new WeakMap();
    const containers = new WeakSet();
    return {
        bind(node, run) {
            actions.set(node, run);
            return node;
        },
        replace(container, rows) {
            if (!containers.has(container)) {
                container.addEventListener('click', event => {
                    for (const node of event.composedPath()) {
                        if (node === container) break;
                        const run = actions.get(node);
                        if (!run) continue;
                        event.stopPropagation();
                        if (!node.disabled) run();
                        break;
                    }
                });
                containers.add(container);
            }
            container.replaceChildren(...rows);
        },
    };
}


// 渲染器创建闭包时捕获原始参数。HTML 里只有本次有效的标记，挂载后立刻移除。
const renderedActions = new WeakMap();
const delegatedRoots = new WeakMap();

function delegateRenderedAction(container, type) {
    let types = delegatedRoots.get(container);
    if (!types) delegatedRoots.set(container, types = new Set());
    if (types.has(type)) return;
    types.add(type);
    container.addEventListener(type, event => {
        for (const control of event.composedPath()) {
            if (control === container) break;
            const bound = renderedActions.get(control);
            if (bound?.container === container && Object.hasOwn(bound.events, type) && !control.disabled) {
                bound.events[type](event, control);
            }
            if (event.cancelBubble) break;
        }
    }, type === 'error'); // 图片等资源错误不会冒泡。
}

function createRenderActions() {
    const nonce = Array.from(crypto.getRandomValues(new Uint32Array(4)), n => n.toString(36)).join('-');
    const pending = new Map();
    let sequence = 0;
    function marker(events) {
        const key = nonce + '-' + sequence++;
        pending.set(key, events);
        return 'data-ui-bind="' + key + '"';
    }
    function bind(container, root) {
        for (const node of root.querySelectorAll('[data-ui-bind]')) {
            const key = node.getAttribute('data-ui-bind');
            node.removeAttribute('data-ui-bind');
            const action = pending.get(key);
            if (!action) continue;
            pending.delete(key);
            renderedActions.set(node, {events: action, container});
            for (const type of Object.keys(action)) delegateRenderedAction(container, type);
        }
    }
    function insert(container, html, before = null) {
        const range = document.createRange();
        range.selectNodeContents(container);
        const fragment = range.createContextualFragment(html);
        const first = fragment.firstElementChild;
        bind(container, fragment);
        container.insertBefore(fragment, before);
        return first;
    }
    return {
        bind: marker,
        click: fn => marker({click: fn}),
        change: fn => marker({change: fn}),
        mount(container, html) {
            container.innerHTML = html;
            bind(container, container);
        },
        append: insert,
        insert,
        replace(node, html) {
            const first = insert(node.parentNode, html, node);
            node.remove();
            return first;
        },
    };
}

// 搜索框在输入时过滤，Escape 清空同一个输入框及其过滤条件。
function bindSearchField(input, filter) {
    input.addEventListener('input', () => filter(input.value));
    input.addEventListener('keydown', event => {
        if (event.key === 'Escape') { input.value = ''; filter(''); }
    });
}

export {
    bindSearchField,
    createListControls,
    createRenderActions,
    uiNode,
};
