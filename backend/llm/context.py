"""每次 LLM 调用的协程上下文。"""
import contextvars
from contextlib import contextmanager


_dispatch = contextvars.ContextVar("llm_dispatch", default=None)


@contextmanager
def dispatch_scope(project_id, ticket_id, agent, action, run_id):
    token = _dispatch.set((project_id, ticket_id, agent, action, run_id))
    try:
        yield
    finally:
        _dispatch.reset(token)


def conversation_run(context):
    bound = _dispatch.get()
    if bound and bound[:4] == (context.project_id, context.ticket_id, context.agent_type, context.action):
        return bound[4]

class _LLMContext:
    """协程安全的 LLM 调用上下文（使用 contextvars）"""
    _ticket_id: contextvars.ContextVar = contextvars.ContextVar('llm_ticket_id', default=None)
    _requirement_id: contextvars.ContextVar = contextvars.ContextVar('llm_requirement_id', default=None)
    _project_id: contextvars.ContextVar = contextvars.ContextVar('llm_project_id', default=None)
    _agent_type: contextvars.ContextVar = contextvars.ContextVar('llm_agent_type', default=None)
    _action: contextvars.ContextVar = contextvars.ContextVar('llm_action', default=None)
    # 一次对话的 turn_id：用户发一条消息 → 这一轮里所有 LLM 调用共享同一个值
    _turn_id: contextvars.ContextVar = contextvars.ContextVar('llm_turn_id', default=None)
    _session_id: contextvars.ContextVar = contextvars.ContextVar('llm_session_id', default=None)
    # v0.20 skill 执行上下文 —— CLI 模式下注入 skill_io MCP server 用。
    # CLI 分支不传 tools（证据见 tests/skills/test_cli_mode_tool_gap.py），
    # skill 的 builtin 工具只能靠 MCP 被命名调用；而 MCP server 是独立进程，
    # 拿不到 Python 侧的 context，只能靠环境变量传产出目录等参数。
    # 形如 {"output_root": "...", "repo": "...", "allowed_exts": [...],
    #       "image_subdir": "...", "tools": ["write_file", ...]}
    _skill_io: contextvars.ContextVar = contextvars.ContextVar('llm_skill_io', default=None)

    @property
    def ticket_id(self): return self._ticket_id.get()
    @ticket_id.setter
    def ticket_id(self, v): self._ticket_id.set(v)

    @property
    def requirement_id(self): return self._requirement_id.get()
    @requirement_id.setter
    def requirement_id(self, v): self._requirement_id.set(v)

    @property
    def project_id(self): return self._project_id.get()
    @project_id.setter
    def project_id(self, v): self._project_id.set(v)

    @property
    def agent_type(self): return self._agent_type.get()
    @agent_type.setter
    def agent_type(self, v): self._agent_type.set(v)

    @property
    def action(self): return self._action.get()
    @action.setter
    def action(self, v): self._action.set(v)

    @property
    def turn_id(self): return self._turn_id.get()
    @turn_id.setter
    def turn_id(self, v): self._turn_id.set(v)

    @property
    def session_id(self): return self._session_id.get()
    @session_id.setter
    def session_id(self, v): self._session_id.set(v)

    @property
    def skill_io(self): return self._skill_io.get()
    @skill_io.setter
    def skill_io(self, v): self._skill_io.set(v)


def _truncate(text: str, max_len: int = 200) -> str:
    """截断文本用于日志显示"""
    if not text:
        return "(empty)"
    if len(text) <= max_len:
        return text
    return text[:max_len] + f"... ({len(text)} chars total)"


def context_label(context) -> str:
    """返回当前上下文标签，用于日志前缀"""
    parts = []
    if context.agent_type:
        parts.append(context.agent_type)
    if context.action:
        parts.append(context.action)
    if context.ticket_id:
        parts.append(context.ticket_id[:12])
    return " | ".join(parts) if parts else "no-context"
