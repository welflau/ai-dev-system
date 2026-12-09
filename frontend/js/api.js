import { API } from '../app.js';
import { addLog } from './workspace-files.js';

// 所有 HTTP 请求共用传输入口。流、表单、二进制及中止信号保持原生 fetch 的语义。
function requestRaw(input, init) {
    return window.fetch(input, init);
}

// ==================== API 工具函数 ====================

async function originalApi(path, options = {}) {
    const url = `${API}${path}`;
    const config = {
        headers: { 'Content-Type': 'application/json' },
        ...options,
    };
    if (config.body && typeof config.body === 'object') {
        config.body = JSON.stringify(config.body);
    }
    try {
        const resp = await requestRaw(url, config);
        if (!resp.ok) {
            const err = await resp.json().catch(() => ({ detail: resp.statusText }));
            const detail = err.detail;
            let msg;
            if (typeof detail === 'string') msg = detail;
            else if (Array.isArray(detail)) msg = detail.map(d => d.msg || JSON.stringify(d)).join('; ');
            else if (detail) msg = JSON.stringify(detail);
            else msg = err.message || `请求失败 (${resp.status})`;
            throw Object.assign(new Error(msg), { status: resp.status });
        }
        return resp.status === 204 ? null : await resp.json();
    } catch (e) {
        console.error(`[API] ${path}:`, e);
        throw e;
    }
}

function _isNoisyApiLog(path, options) {
    const method = String(options.method || 'GET').toUpperCase();
    if (method !== 'GET') return false;
    const p = String(path || '');
    return /\/(board|health|metrics|hooks\/status)(\?|$)/.test(p)
        || /\/pipeline(\?|$)/.test(p)
        || /\/requirements\/?(\?|$)/.test(p);
}

// 拦截 API 请求，添加日志记录
async function api(path, options = {}) {
    const startTime = Date.now();
    const silent = _isNoisyApiLog(path, options);
    if (!silent) addLog('info', `API 请求: ${options.method || 'GET'} ${path}`);

    try {
        const result = await originalApi(path, options);
        const duration = Date.now() - startTime;
        if (!silent) addLog('success', `API 响应: ${path} (${duration}ms)`);
        return result;
    } catch (e) {
        const duration = Date.now() - startTime;
        addLog('error', `API 失败: ${path} (${duration}ms) - ${e.message}`);
        throw e;
    }
}

export {
    api,
    originalApi,
    requestRaw,
};
