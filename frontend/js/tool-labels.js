// tool_input 中哪个字段最能代表「在做什么」
const _TOOL_INPUT_KEY = {
    search_knowledge: 'query', search_ticket_history: 'query',
    fetch_url: 'url', git_read_file: 'path', git_log: 'branch',
    git_switch_branch: 'branch', generate_document: 'filename',
    confirm_save_doc: 'filename', confirm_requirement: 'title',
    confirm_bug: 'title', load_skill: 'skill_id',
    read_local_file: 'path', ue_call: 'function',
    get_requirement_pipeline: 'requirement_id',
    get_ticket_status: 'ticket_id',
    get_requirement_logs: 'requirement_id',
    install_project_skill: 'dir_name',
    // 新增工具
    web_search: 'query', grep: 'pattern', glob: 'pattern',
    shell: 'command', list_directory: 'path',
    save_memory: 'title', read_files: 'paths',
    browse_marketplace: 'dir_name',
};

/**
 * 从工具 input 里提取一条可读的字符串摘要（跳过嵌套对象，钻 params/input/args）。
 * 背景：DeferExecuteTool 等转发工具的 input 是 { toolName, params: {...} } 嵌套结构，
 * 旧逻辑 Object.values()[0] 取到对象后 String() 变成 "[object Object]"（后台任务面板 + 聊天时间轴都中招）。
 */
function _firstInputString(input, depth) {
    if (typeof input === 'string') return input.trim();
    if (!input || typeof input !== 'object' || (depth || 0) > 3) return '';
    // 1) 优先取有语义的字段，且值必须是 string/number
    const keys = ['command', 'cmd', 'path', 'pattern', 'prompt', 'query', 'url', 'file_path', 'description', 'title', 'toolName'];
    for (const k of keys) {
        const v = input[k];
        if (typeof v === 'string' && v.trim()) return v.trim();
        if (typeof v === 'number') return String(v);
    }
    // 2) 钻进常见嵌套容器（DeferExecuteTool.params 等）
    for (const k of ['params', 'input', 'args', 'tool_input']) {
        const v = input[k];
        if (v && typeof v === 'object') {
            const s = _firstInputString(v, (depth || 0) + 1);
            if (s) return s;
        }
    }
    // 3) 兜底：第一个原始字符串/数字值，跳过对象数组
    for (const v of Object.values(input)) {
        if ((typeof v === 'string' && v.trim()) || typeof v === 'number') return String(v).trim();
    }
    return '';
}

function _extractArgsHint(toolName, input) {
    if (!input) return '';
    const key = _TOOL_INPUT_KEY[toolName];
    if (key && input[key]) {
        const val = String(input[key]);
        // 搜索类工具用引号包裹，更像 CodeBuddy 风格
        const quoteTools = new Set(['web_search', 'search_knowledge', 'grep', 'glob', 'fetch_url']);
        return quoteTools.has(toolName) ? `"${val.slice(0, 58)}"` : val.slice(0, 60);
    }
    // fallback：提取第一条可读字符串（跳过嵌套对象，避免 "[object Object]"）
    const firstVal = _firstInputString(input);
    return firstVal ? firstVal.slice(0, 60) : '';
}

const _TOOL_LABELS = {
    search_knowledge: '🔍 搜索知识库',
    search_ticket_history: '🗂 检索历史工单',
    fetch_url: '🌐 访问链接',
    git_log: '📜 查提交历史',
    git_read_file: '📄 读取文件',
    git_list_branches: '🌿 列出分支',
    git_switch_branch: '🔀 切换分支',
    git_merge: '🔀 合并分支',
    generate_document: '📝 生成文档',
    confirm_save_doc: '💾 准备保存文档',
    confirm_requirement: '📋 识别需求',
    confirm_requirements_batch: '📋 识别多个需求',
    confirm_bug: '🐛 识别 BUG',
    confirm_project: '🏗 识别新建项目',
    generate_video: '🎬 准备生成视频',
    install_local_skill: '🧩 安装本地 Skill',
    confirm_video_gate: '🎬 确认视频产物',
    close_requirement: '🚫 关闭需求',
    pause_requirement: '⏸ 暂停需求',
    resume_requirement: '▶ 恢复需求',
    get_requirement_pipeline: '🔍 查需求进度',
    get_ticket_status: '📊 查工单状态',
    get_requirement_logs: '📋 查工单日志',
    get_build_logs: '🔧 查构建日志',
    get_memory: '🧠 查 Agent 记忆',
    competitor_analysis: '🔎 竞品分析',
    load_skill: '📚 加载 Skill',
    read_local_file: '📂 读取本地文件',
    ue_call: '🎮 UE Editor 操作',
    // 新增工具（对标 Gemini CLI）
    glob: '🔍 查找文件',
    grep: '🔎 搜索文件内容',
    list_directory: '📁 列出目录',
    shell: '⚡ 执行命令',
    web_search: '🌐 联网搜索',
    save_memory: '💡 保存记忆',
    read_files: '📄 读取文件',
    browse_marketplace: '🛒 浏览技能市场',
    install_project_skill: '📦 安装 Skill',
};

export { _TOOL_LABELS, _extractArgsHint, _firstInputString };
