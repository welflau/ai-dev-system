// 内置预览与 ADS 共用服务；历史工单可能保存了上一次启动的本机端口。
export function builtinPreviewHref(raw, origin = window.location.origin) {
    if (typeof raw !== 'string' || !/^(?:\/api\/|https?:\/\/)/i.test(raw)) return '';
    try {
        const url = new URL(raw, origin);
        if (url.username || url.password ||
            (url.origin !== origin && !['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)) ||
            !/^\/api\/projects\/[^/]+\/preview\/(dev|test|prod)(?:\/|$)/.test(url.pathname)) return '';
        return origin + url.pathname + url.search + url.hash;
    } catch { return ''; }
}

export function previewHref(raw) {
    const builtin = builtinPreviewHref(raw);
    if (builtin) return builtin;
    try {
        const url = new URL(raw, window.location.origin);
        return raw && ['http:', 'https:'].includes(url.protocol) ? url.href : '';
    } catch { return ''; }
}
