// HTML 文本和属性分别保留各自的转义语义。
function escHtml(str) {
    if (!str) return '';
    const div = document.createElement('div');
    div.textContent = String(str);
    return div.innerHTML;
}

function escapeHtml(str) {
    if (str === null || str === undefined || str === '') return '';
    const s = Array.isArray(str) ? str.join(' ') : String(str);
    // 单引号也要转义：置入单引号包裹的 HTML 属性 / 内联 onclick 参数时，
    // 未转义的 ' 会闭合字符串并注入代码。&#39; 在 HTML 属性上下文中安全。
    return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

export { escHtml, escapeHtml };
