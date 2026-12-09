"""HTTP 查询循环的边界：不联网，不访问真实工具和权限存储。"""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from checkpoint.service import checkpoint_service
from hooks.types import HookEvent
from permissions.gate import permission_gate
from query_engine.engine import QueryEngine


class Model:
    is_configured = True

    def __init__(self, *rounds):
        self.rounds = iter(rounds)
        self.history = []
        self.closed = 0

    async def _iter_tool_chunks(self, messages, *args, **kwargs):
        self.history.append(deepcopy(messages))
        try:
            for chunk in next(self.rounds):
                yield chunk
        finally:
            self.closed += 1


def call(name, i):
    return {"type": "tool_use_block", "id": i, "name": name, "input": {"example": i}}


STOP = {"type": "stop", "usage": {"input_tokens": 4, "output_tokens": 7}, "stop_reason": "max_tokens"}


@pytest.mark.asyncio
@pytest.mark.parametrize("block", ["pre", "permission"])
async def test_rejected_finish_skips_capture_and_keeps_following_call(monkeypatch, block):
    order = []
    model = Model([call("finish", "bad"), call("example", "ok"), STOP],
                  [{"type": "text_delta", "delta": "reply"}, STOP])
    card = {"type": "example"}

    async def hook(ctx, **kwargs):
        if ctx.event in (HookEvent.PRE_TOOL_USE, HookEvent.POST_TOOL_USE):
            order.append((ctx.event.value, ctx.tool_name))
            if ctx.event == HookEvent.PRE_TOOL_USE:
                assert kwargs["blocking"] is True
                if ctx.tool_name == "finish" and block == "pre":
                    raise RuntimeError("blocked")

    async def check(name, data, ctx):
        order.append(("gate", name))
        if name == "finish":
            raise RuntimeError("blocked")

    async def capture(name, data, ctx):
        order.append(("capture", name))

    async def execute(name, data, ctx):
        order.append(("execute", name))
        return "example result", card

    monkeypatch.setattr(permission_gate, "check", check)
    monkeypatch.setattr(checkpoint_service, "maybe_capture_for_tool", capture)
    engine = QueryEngine(model, SimpleNamespace(execute=execute), hooks=SimpleNamespace(emit=hook))
    events = [e async for e in engine.run([], "", [], {})]
    assert order == ([("PreToolUse", "finish")] + ([("gate", "finish")] if block == "permission" else [])
                     + [(step, "example") for step in ("PreToolUse", "gate", "capture", "execute", "PostToolUse")])
    assert [type(e).__name__ for e in events] == ["RoundStartEvent", "ToolStartEvent", "ToolErrorEvent",
            "ToolStartEvent", "ToolDoneEvent", "ActionEvent", "RoundStartEvent", "TextDeltaEvent", "MessageDoneEvent"]
    rejected, succeeded = model.history[1][-1]["content"]
    assert rejected["tool_use_id"] == "bad" and rejected["is_error"] and "blocked" in rejected["content"]
    assert succeeded == {"type": "tool_result", "tool_use_id": "ok", "content": "example result"}
    done = events[-1]
    assert (done.final_action, done.total_tokens, done.rounds, done.stop_reason) == (card, 22, 2, "max_tokens")


@pytest.mark.asyncio
async def test_executed_finish_error_terminates_before_remaining_tools(monkeypatch):
    monkeypatch.setattr("query_engine.engine.lookup_error_playbook", AsyncMock(return_value=[]))
    monkeypatch.setattr(permission_gate, "check", AsyncMock())
    monkeypatch.setattr(checkpoint_service, "maybe_capture_for_tool", AsyncMock())
    execute = AsyncMock(side_effect=RuntimeError("example failed"))
    hook = AsyncMock()
    engine = QueryEngine(Model([call("finish", "1"), call("skipped", "2"), STOP]), SimpleNamespace(execute=execute),
                         hooks=SimpleNamespace(emit=hook))
    events = [e async for e in engine.run([], "", [], {})]
    assert [type(e).__name__ for e in events] == ["RoundStartEvent", "ToolStartEvent", "ToolErrorEvent", "MessageDoneEvent"]
    assert events[-2].error == "example failed"
    assert (events[-1].rounds, events[-1].total_tokens) == (1, 11)
    assert execute.await_count == 1
    assert [args.args[0].event for args in hook.await_args_list][-2:] == [HookEvent.TOOL_ERROR, HookEvent.SESSION_END]


@pytest.mark.asyncio
async def test_http_close_releases_provider_before_returning():
    model = Model([{"type": "text_delta", "delta": "hello"}, STOP])
    engine = QueryEngine(model, SimpleNamespace())
    stream = engine.run([], "", [], {})
    await anext(stream)
    assert (await anext(stream)).delta == "hello"
    await stream.aclose()
    assert model.closed == 1 and engine.budget.used_turns == 0


@pytest.mark.asyncio
async def test_close_reaches_anthropic_transport_through_client_adapter():
    from llm.client import ChatClient

    transport = Model([{"type": "text_delta", "delta": "first"}, STOP])
    class Client:
        is_configured = True
        api_format = "anthropic"
        _iter_tool_chunks = ChatClient._iter_tool_chunks
        _call_anthropic_tools_stream = transport._iter_tool_chunks

    stream = QueryEngine(Client(), SimpleNamespace()).run([], "", [], {})
    await anext(stream)
    assert (await anext(stream)).delta == "first"
    await stream.aclose()
    assert transport.closed == 1
