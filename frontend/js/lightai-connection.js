// Static UI files may update before the running ADS process has reloaded.
export function lightAIConnectionResult(result) {
    if (result?.status !== 'error') return result;
    const message = result.message || '';
    if (message.includes('HTTP 429')) return {
        status: 'rate_limited', message: '生成请求暂时受限（HTTP 429），请稍后重试。这不表示 Key 失效。',
    };
    if (message.includes('HTTP 401')) return {status: 'auth_rejected', message};
    if (message.includes('HTTP 403')) return {status: 'forbidden', message: '没有生成接口的访问权限（HTTP 403），请核对账号权限'};
    return {status: 'unverified', message};
}
