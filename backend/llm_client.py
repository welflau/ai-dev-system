"""
AI 自动开发系统 - LLM 客户端
支持 Anthropic Messages API（原生）和 OpenAI 兼容 API
通过 LLM_API_FORMAT 环境变量切换：anthropic / openai（默认 anthropic）
"""
import logging
from typing import Any, AsyncGenerator, Dict, List, Optional

from config import settings
from llm.calls import install_model_host
from llm.host import build_model_host
from llm.client import ChatClient
from llm.cli.adapters import _CLI_ADAPTERS, cli_needs_repo_cwd
from llm.cli.invocation import CliHooks
from llm.cli.models import (
    CLI_MODEL_OPTIONS, _CLI_MODEL_RUNTIME, _parse_cursor_list_models, _parse_help_supported_models,
    _read_codebuddy_local_models, get_cli_model_options, refresh_models,
)
from llm.cli.runner import _await_cancelled, kill_process_tree as _kill_cli_proc_tree
from llm.cli.settings_args import build_settings_args
from llm.cli.stream_parser import normalize_cli_usage as _normalize_cli_usage
from llm.context import _LLMContext, _truncate, context_label
from llm.process_registry import TicketProcesses
from llm.routing import read_agent_config
from llm.pricing import _MODEL_PRICING, _calc_cost_usd
from llm.protocol import _THINKING_CAPABLE_MODELS, _model_supports_thinking
from llm.tool_prompt import _tools_to_action_protocol

logger = logging.getLogger("llm")


# ==================== LLM 会话记录上下文 ====================

_llm_ctx = _LLMContext()

# 工单停止：登记正在跑的 CLI 子进程，点「停止」时按 ticket_id 杀进程树。
# 不登记的话 cancel 只改 tickets.status，codebuddy --print 会继续流思考。
_LIVE_CLI_PROCS: Dict[str, list] = {}
_ABORTED_TICKETS: set = set()
_ABORT_EVENTS: Dict[str, Any] = {}


def _processes() -> TicketProcesses:
    # 兼容旧消费者替换独立的登记容器；一次操作始终使用同一组引用。
    return TicketProcesses(_LIVE_CLI_PROCS, _ABORTED_TICKETS, _ABORT_EVENTS)


def _ensure_abort_event(ticket_id: str):
    return _processes().abort_event(ticket_id)


def register_cli_proc(proc, ticket_id: str = "") -> None:
    _processes().register(proc, ticket_id or _llm_ctx.ticket_id)


def ticket_has_live_cli(ticket_id: str) -> bool:
    return _processes().has_live(ticket_id)


def unregister_cli_proc(proc) -> None:
    _processes().unregister(proc, _llm_ctx.ticket_id)


def clear_ticket_cli_abort(ticket_id: str) -> None:
    _processes().clear_abort(ticket_id)


def ticket_cli_was_aborted(ticket_id: str = "") -> bool:
    return _processes().was_aborted(ticket_id or _llm_ctx.ticket_id)


async def abort_ticket_cli(ticket_id: str) -> int:
    return await _processes().abort(ticket_id, kill=_kill_cli_proc_tree)


def set_skill_io_context(
    output_root: str = "",
    repo: str = "",
    allowed_exts: Optional[List[str]] = None,
    image_subdir: str = "",
    tools: Optional[List[str]] = None,
    knowledge_root: str = "",
    write_mode: str = "",
    project_id: str = "",
    ticket_id: str = "",
    ticket_title: str = "",
    requirement_id: str = "",
    session_id: str = "",
    skill_id: str = "",
    dispatch_run_id: str = "",
):
    """声明本次 LLM 调用处于某个 skill 的执行上下文里（SkillRunner 调用）。

    只在 CLI 模式下有用 —— API 模式的工具走 `tools` 参数，不需要 MCP。
    传空 output_root 等于清除（SkillRunner 执行完要还原，否则后续的普通
    聊天调用会带着上一个 skill 的产出目录）。
    """
    _llm_ctx.skill_io = {
        "output_root": output_root,
        "repo": repo,
        "allowed_exts": list(allowed_exts or []),
        "image_subdir": image_subdir,
        "tools": list(tools or []),
        "knowledge_root": knowledge_root or "",
        "write_mode": write_mode or "",
        "project_id": project_id or "",
        "ticket_id": ticket_id or "",
        "ticket_title": ticket_title or "",
        "requirement_id": requirement_id or "",
        "session_id": session_id or "",
        "skill_id": skill_id or "",
        "dispatch_run_id": dispatch_run_id,
    } if output_root else None


# ── 工单实时思考流累加缓冲（供后台任务面板打开/刷新时回填完整上下文）──────────────
_TICKET_LIVE_STREAM: dict[str, str] = {}
_TICKET_LIVE_STREAM_MAX = 120_000


def append_ticket_live_stream(ticket_id: str, delta: str) -> None:
    if not ticket_id or not delta:
        return
    prev = _TICKET_LIVE_STREAM.get(ticket_id, "")
    merged = prev + delta
    if len(merged) > _TICKET_LIVE_STREAM_MAX:
        merged = "…(早期输出已省略)\n" + merged[-_TICKET_LIVE_STREAM_MAX:]
    _TICKET_LIVE_STREAM[ticket_id] = merged


def get_ticket_live_stream(ticket_id: str) -> str:
    if not ticket_id:
        return ""
    return _TICKET_LIVE_STREAM.get(ticket_id, "")


def clear_ticket_live_stream(ticket_id: str) -> None:
    if ticket_id:
        _TICKET_LIVE_STREAM.pop(ticket_id, None)


def set_llm_context(
    ticket_id: str = None,
    requirement_id: str = None,
    project_id: str = None,
    agent_type: str = None,
    action: str = None,
    turn_id: str = None,
    session_id: str = None,
):
    """设置 LLM 调用上下文（在 Agent 执行前调用，协程安全）"""
    if ticket_id and (_llm_ctx.ticket_id != ticket_id or _llm_ctx.action != action):
        clear_ticket_live_stream(ticket_id)
    _llm_ctx.ticket_id = ticket_id
    _llm_ctx.requirement_id = requirement_id
    _llm_ctx.project_id = project_id
    _llm_ctx.agent_type = agent_type
    _llm_ctx.action = action
    _llm_ctx.turn_id = turn_id
    _llm_ctx.session_id = session_id


def clear_llm_context():
    """清除 LLM 调用上下文"""
    _llm_ctx.ticket_id = None
    _llm_ctx.requirement_id = None
    _llm_ctx.project_id = None
    _llm_ctx.agent_type = None
    _llm_ctx.action = None
    _llm_ctx.turn_id = None
    _llm_ctx.session_id = None


def _ctx_label() -> str:
    return context_label(_llm_ctx)


async def fetch_cli_models(cli_type: str, cli_cmd: str = "") -> Dict[str, Any]:
    return await refresh_models(cli_type, cli_cmd, resolve_cmd=LLMClient._resolve_cmd, decode=LLMClient._decode_cli_text)


class LLMClient(ChatClient):
    """兼容入口：按当前 Agent 路由，调用时获取上下文与工单登记服务。"""

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        super().__init__(config, defaults=settings)

    @property
    def _context(self):
        return _llm_ctx

    def _cli_hooks(self):
        return CliHooks(context=_llm_ctx, register=register_cli_proc, unregister=unregister_cli_proc,
                        was_aborted=ticket_cli_was_aborted, abort_event=_ensure_abort_event,
                        kill=_kill_cli_proc_tree, append=append_ticket_live_stream)

    @staticmethod
    def _build_settings_args(cli_type: str, cwd: Optional[str]) -> tuple:
        return build_settings_args(cli_type, cwd, _llm_ctx)

    async def chat(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.7,
        max_tokens: int = 4096,
        *, model: Optional[str] = None,
    ) -> str:
        """异步聊天补全（facade：按 agent 上下文路由到生效客户端）"""
        client = await get_effective_llm_client()
        if model:
            return await client.chat_with_model(model, messages, temperature, max_tokens)
        return await client._chat(messages, temperature, max_tokens)

    async def chat_json(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.3,
        max_tokens: int = 16000,
    ) -> Any:
        """聊天并解析 JSON 响应（facade）"""
        client = await get_effective_llm_client()
        return await client._chat_json(messages, temperature, max_tokens)

    async def chat_with_tools(
        self,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
        tool_executor,          # SkillExecutor 实例，需实现 async execute(name, input) -> str
        max_rounds: int = 10,
        temperature: float = 0.3,
        max_tokens: int = 16000,
        system: str = "",
    ) -> Dict[str, Any]:
        """带工具的 ReAct 循环（facade）"""
        client = await get_effective_llm_client()
        return await client._chat_with_tools(
            messages, tools, tool_executor, max_rounds, temperature, max_tokens, system
        )

    async def chat_with_tools_stream(
        self,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
        tool_executor,
        max_rounds: int = 10,
        temperature: float = 0.3,
        max_tokens: int = 16000,
        system: str = "",
        budget=None,   # Optional[query_engine.Budget]
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """带工具的 ReAct 流式循环（facade）"""
        client = await get_effective_llm_client()
        async for ev in client._chat_with_tools_stream(
            messages, tools, tool_executor, max_rounds, temperature, max_tokens, system, budget
        ):
            yield ev


# 全局 LLM 客户端
llm_client = LLMClient()


# ==================== Agent 级 LLM 配置路由 ====================
# 各 Agent 可覆盖全局配置（表 agent_llm_config）。路由依据：_llm_ctx.agent_type
# （已由 chat API / orchestrator 的 set_llm_context(agent_type=...) 设置）。
# 无 agent 上下文或无覆盖 → 回退全局单例 llm_client。

_agent_clients: Dict[str, "LLMClient"] = {}   # agent_type -> 覆盖后的客户端（缓存）


def _invalidate_agent_client(agent_type: Optional[str] = None) -> None:
    """配置写入后失效缓存。agent_type=None 全清。"""
    if agent_type is None:
        _agent_clients.clear()
    else:
        _agent_clients.pop(agent_type, None)


async def get_agent_llm_config(agent_type: str) -> Optional[Dict[str, Any]]:
    return await read_agent_config(agent_type, settings)


async def get_effective_llm_client() -> "LLMClient":
    """按当前 agent_type 上下文返回生效的 LLMClient（per-agent 覆盖 or 全局单例）。"""
    agent = _llm_ctx.agent_type
    if not agent:
        return llm_client
    cfg = await get_agent_llm_config(agent)
    if not cfg:
        return llm_client
    client = _agent_clients.get(agent)
    if client is None:
        client = LLMClient(config=cfg)
        _agent_clients[agent] = client
    return client


# Composition point shared by the HTTP application, orchestrator and desktop entry.
install_model_host(build_model_host(
    default=lambda: llm_client, effective=lambda: get_effective_llm_client(),
    context=lambda: _llm_ctx, set_call=set_llm_context, set_skill=set_skill_io_context,
))
