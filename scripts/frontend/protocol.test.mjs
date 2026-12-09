import assert from 'node:assert/strict';
import test from 'node:test';
import { api, requestRaw } from '../../frontend/js/api.js';
import { projectState } from '../../frontend/js/state.js';
import { connectSSE, disconnectSSE, _debouncedSSERefresh } from '../../frontend/js/sse.js';
import { initEventsWorkItems } from '../../frontend/js/events/work-items.js';
import { initEventsChatAgents } from '../../frontend/js/events/chat-agents.js';

function environment(t, nodes, fetch) {
    const original = new Map();
    function replace(key, value) {
        if (!original.has(key)) original.set(key, Object.getOwnPropertyDescriptor(globalThis, key));
        Object.defineProperty(globalThis, key, { value, configurable: true, writable: true });
    }
    replace('window', {fetch});
    replace('document', {
        getElementById: key => nodes[key],
        createElement: () => ({
            style: {},
            set textContent(value) { this.innerHTML = value; },
            get textContent() { return this.innerHTML || ''; },
        }),
    });
    t.after(() => {
        for (const [key, descriptor] of original) {
            if (descriptor) Object.defineProperty(globalThis, key, descriptor);
            else delete globalThis[key];
        }
    });
    return replace;
}

test('项目连接、在途事件、刷新与重连定时器都限定于同一次连接', async t => {
    const connections = [], requests = [], toasts = [], timers = new Map(), cancelled = [];
    class Events {
        handlers = [];
        constructor(url) { this.url = url; connections.push(this); }
        addEventListener(type, fn) { this.handlers.push([type, fn]); }
        close() { this.closed = true; }
    }
    const replace = environment(t, {toastContainer: {appendChild: el => toasts.push(el.innerHTML)}},
        async url => { requests.push(url); return Response.json({board: {}}); });
    replace('EventSource', Events);
    replace('setTimeout', (fn, ms) => { timers.set(ms, fn); return ms; });
    replace('clearTimeout', id => { if (id != null) cancelled.push(id); });
    initEventsWorkItems();
    initEventsChatAgents();
    projectState.currentProjectId = 'p1';
    connectSSE('p1');
    const first = connections[0];
    assert.equal(first.url, '/api/projects/p1/events');
    const rejected = first.handlers.filter(([type]) => type === 'ticket_rejected');
    assert.equal(rejected.length, 1);
    const event = { data: JSON.stringify({reason: '改文案'}) };
    rejected[0][1](event);
    await new Promise(setImmediate); // Drain the board response before restoring the test DOM.
    assert.match(toasts[0], /工单被打回: 改文案/);
    assert.deepEqual(requests, ['/api/projects/p1/board']);
    assert.equal(first.handlers.filter(([type]) => type === 'agent_working').length, 2);
    _debouncedSSERefresh();
    first.onerror();
    assert.ok(first.closed);
    projectState.currentProjectId = 'p2';
    timers.get(30000)();
    assert.equal(connections.length, 1);
    connectSSE('p2');
    assert.deepEqual(connections[1].handlers.map(([type]) => type), first.handlers.map(([type]) => type));
    first.onerror();
    rejected[0][1](event);
    timers.get(800)();
    assert.equal(toasts.length, 1);
    assert.equal(requests.length, 1);
    assert.ok(!connections[1].closed);
    assert.ok(cancelled.includes(800) && cancelled.includes(30000));
    // Reenter the same project: a late retry from its previous visit must also do nothing.
    projectState.currentProjectId = 'p1';
    connectSSE('p1');
    timers.get(30000)();
    assert.equal(connections.length, 3);
    disconnectSSE();
    projectState.currentProjectId = null;
});

test('JSON 验证错误保留 HTTP 状态；原始上传、流和取消信号直接传给传输层', async t => {
    const requests = [], logs = [];
    environment(t, {logPanelEntries: {children: [], querySelector: () => null,
        appendChild: el => logs.push(el.className)}}, async (url, options) => {
        requests.push({url, options});
        return Response.json({detail: [{msg:'标题必填'}]}, {status:422});
    });
    await assert.rejects(api('/projects', {method:'POST', body:{title:''}}),
        e => e.status === 422 && e.message === '标题必填');
    assert.equal(requests[0].url, '/api/projects');
    assert.equal(requests[0].options.body, '{"title":""}');
    assert.deepEqual(logs, ['log-entry info', 'log-entry error']);
    const options = {method:'POST', signal:new AbortController().signal, body:new FormData()};
    assert.equal((await requestRaw('/api/upload', options)).status, 422);
    assert.equal(requests[1].options, options);
    window.fetch = async () => new Response(null, {status:204});
    assert.equal(await api('/automation/tasks/sample', {method:'DELETE'}), null);
});
