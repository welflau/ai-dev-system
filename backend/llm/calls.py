"""L0 model capabilities and the host bindings used by actions, agents and skills."""
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from typing import Any, Protocol


class QueryModel(Protocol):
    """QueryEngine consumes one normalized HTTP or CLI round at a time."""

    @property
    def is_configured(self) -> bool: ...

    @property
    def api_format(self) -> str: ...

    def stream_tool_round(self, messages: list, tools: list, system: str, *,
                          temperature: float, max_tokens: int, enable_thinking: bool = False,
                          thinking_budget: int = 8000) -> AsyncGenerator[dict, None]: ...

    def stream_cli_round(self, messages: list, temperature: float, max_tokens: int,
                         resume_session_id: str = "",
                         timeout_override: float | None = None) -> AsyncGenerator[dict, None]:
        """None uses the client's timeout. A nonpositive budget expires without launching the CLI."""
        ...


class ModelClient(QueryModel, Protocol):
    async def chat(self, messages: list, temperature: float = 0.7,
                   max_tokens: int = 4096, *, model: str | None = None) -> str: ...

    async def chat_json(self, messages: list, temperature: float = 0.3,
                        max_tokens: int = 16000) -> Any: ...

    async def generate(self, prompt: str, **kwargs) -> str: ...

    async def chat_with_tools(self, messages: list, tools: list, tool_executor,
                              max_rounds: int = 10, temperature: float = 0.3,
                              max_tokens: int = 16000, system: str = "") -> dict: ...


@dataclass(frozen=True)
class AuditIdentity:
    project_id: str | None = None
    ticket_id: str | None = None
    agent_type: str | None = None


@dataclass(frozen=True)
class ModelHost:
    default: Callable[[], ModelClient]
    effective: Callable[[], Awaitable[QueryModel]]
    identity: Callable[[], AuditIdentity]
    call_scope: Callable[..., AbstractContextManager]
    skill_scope: Callable[..., AbstractContextManager]


_host: ModelHost | None = None


def install_model_host(host: ModelHost) -> None:
    global _host
    _host = host


def _production() -> ModelHost:
    if _host is None:
        raise RuntimeError("Model host is not installed; pass llm_client to the standalone component.")
    return _host


def audit_identity() -> AuditIdentity:
    return _host.identity() if _host else AuditIdentity()


def model_call_scope(**identity):
    return _host.call_scope(**identity) if _host else nullcontext()


def skill_io_scope(**options):
    return _host.skill_scope(**options) if _host else nullcontext()


def bind_model(component, client: ModelClient | None):
    if client is not None and isinstance(component, ModelConsumer):
        component.bind_model(client)
    return component


class ModelConsumer:
    """Resolve only when used: discovering plugins or listing agents needs no model."""

    _model_override: ModelClient | None = None

    def __init__(self, *, llm_client: ModelClient | None = None):
        self._model_override = llm_client

    @property
    def model_client(self) -> ModelClient:
        return self._model_override if self._model_override is not None else _production().default()

    async def query_model(self) -> QueryModel:
        return self._model_override if self._model_override is not None else await _production().effective()

    def bind_model(self, client: ModelClient) -> None:
        self._model_override = client

    def with_model(self, component):
        return bind_model(component, self._model_override)
