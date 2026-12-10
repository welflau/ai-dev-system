import { API } from '../app.js';
import { loadPipeline } from './pipeline.js';
import { refreshBoard } from './projects.js';
import { loadTicketGraph, loadTicketList } from './requirements.js';
import { projectState } from './state.js';

// 项目连接拥有自己的重连、轮询与合并刷新。切换项目时一次收回。
const projectEventListeners = [];
const projectFeed = { epoch: 0, source: null, refresh: null, retry: null, poll: null };

function _debouncedSSERefresh() {
    const epoch = projectFeed.epoch;
    clearTimeout(projectFeed.refresh);
    projectFeed.refresh = setTimeout(() => {
        if (epoch !== projectFeed.epoch) return;
        projectFeed.refresh = null;
        refreshBoard();
        loadTicketList();
        loadTicketGraph();
        if (projectState.currentPipelineReqId) loadPipeline(projectState.currentPipelineReqId);
    }, 800);
}

function registerProjectEvent(type, listener) {
    projectEventListeners.push([type, listener]);
}

// 全局频道（/api/events/global）的事件登记：connectGlobalSSE（observability.js）建连时统一挂上
const globalEventListeners = [];

function registerGlobalEvent(type, listener) {
    globalEventListeners.push([type, listener]);
}

function connectSSE(projectId) {
    disconnectSSE();
    const epoch = projectFeed.epoch;
    try {
        const source = new EventSource(`${API}/projects/${projectId}/events`);
        projectFeed.source = source;
        for (const [type, listener] of projectEventListeners) {
            source.addEventListener(type, event => {
                if (projectFeed.source === source) listener.call(source, event);
            });
        }
        source.onerror = () => {
            if (projectFeed.source !== source) return;
            console.warn('[SSE] 连接断开，30 秒后重连');
            source.close();
            projectFeed.source = null;
            projectFeed.retry = setTimeout(() => {
                if (epoch === projectFeed.epoch && projectState.currentProjectId === projectId) connectSSE(projectId);
            }, 30000);
        };
    } catch {
        projectFeed.source?.close();
        projectFeed.source = null;
        console.warn('[SSE] 不支持或连接失败，使用轮询降级');
        projectFeed.poll = setInterval(() => {
            if (epoch !== projectFeed.epoch) return;
            if (projectState.currentProjectId === projectId) refreshBoard();
            else disconnectSSE();
        }, 30000);
    }
}

function disconnectSSE() {
    ++projectFeed.epoch;
    const source = projectFeed.source;
    projectFeed.source = null;
    source?.close();
    clearTimeout(projectFeed.retry);
    clearTimeout(projectFeed.refresh);
    clearInterval(projectFeed.poll);
    projectFeed.retry = projectFeed.refresh = projectFeed.poll = null;
}

export {
    _debouncedSSERefresh,
    connectSSE,
    disconnectSSE,
    globalEventListeners,
    projectFeed,
    registerGlobalEvent,
    registerProjectEvent,
};
