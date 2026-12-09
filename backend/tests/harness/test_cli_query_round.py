"""回放查询引擎已经解码的 CLI 事件；不启动 CLI，不执行真实工具。"""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from checkpoint.service import checkpoint_service
from query_engine.engine import QueryEngine
from query_engine.budget import Budget
from query_engine.events import BudgetExceededEvent


class Replay:
    api_format = "cli"
    is_configured = True

    def __init__(self, events):
        self.events = events
        self.closed = False

    async def _call_cli_stream(self, messages, **kwargs):
        self.request = (messages, kwargs)
        try:
            for event in self.events:
                yield event
        finally:
            self.closed = True


@pytest.mark.asyncio
async def test_clock_expires_after_round_check_before_injected_cli_dispatch(monkeypatch):
    import query_engine.budget as budget_module

    budget = Budget(max_seconds=5)
    # The pre-round check sees time remaining. Dispatch sees the deadline.
    clock = iter([4.9, 5.0])
    monkeypatch.setattr(budget_module, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    budget._start_time = 0
    cli = Replay([])
    engine = QueryEngine(cli, SimpleNamespace(), budget=budget)
    end = AsyncMock()
    monkeypatch.setattr(engine, "_emit_session_end", end)
    events = [ev async for ev in engine.run([], "", [], {})]
    assert isinstance(events[-1], BudgetExceededEvent)
    assert not hasattr(cli, "request")
    assert (budget.used_tokens, budget.used_turns) == (0, 0)
    end.assert_awaited_once_with({}, 0, "budget_exceeded")


@pytest.mark.asyncio
async def test_cli_events_deduplicate_start_and_keep_card_usage_and_session(monkeypatch):
    capture = AsyncMock()
    monkeypatch.setattr(checkpoint_service, "maybe_capture_for_tool", capture)
    start = {"type":"cli_tool_start","tool_use_id":"t","name":"confirm_bug","input":{"title":"sample"}}
    cli = Replay([{"type":"cli_session_id","session_id":"new"}, start, start,
                  {"type":"cli_tool_result","tool_use_id":"t","result":"{}"},
                  {"type":"thinking_delta","delta":"thinking"}, {"type":"text_delta","delta":"reply"},
                  {"type":"stop","usage":{"input_tokens":4,"output_tokens":5}}])
    executor = SimpleNamespace(execute=AsyncMock())
    engine = QueryEngine(cli, executor, resume_session_id="old")
    events = [ev async for ev in engine.run([], "system", [], {})]
    assert [type(e).__name__ for e in events] == ["RoundStartEvent","CliSessionIdEvent","ToolStartEvent","ToolDoneEvent",
            "ActionEvent","ThinkingDeltaEvent","TextDeltaEvent","ThinkingDoneEvent","MessageDoneEvent"]
    done = events[-1]
    assert done.full_text == "reply" and done.total_tokens == 9
    assert done.all_confirm_results == [done.final_action] and done.thinking_steps[0]["tool"] == "confirm_bug"
    assert cli.request[0][0]["content"] == "system" and cli.request[1]["resume_session_id"] == "old"
    executor.execute.assert_not_awaited()
    capture.assert_awaited_once()


@pytest.mark.asyncio
async def test_close_chat_stream_releases_cli_iterator_on_return():
    cli = Replay([{"type":"text_delta","delta":"first"}, {"type":"text_delta","delta":"second"}])
    stream = QueryEngine(cli, SimpleNamespace()).run([], "", [], {})
    await anext(stream)
    first = await anext(stream)
    assert first.delta == "first"
    await stream.aclose()
    assert cli.closed


@pytest.mark.asyncio
@pytest.mark.parametrize("body,params,card,display", [
    ("traits: a, ,b\ntitle: Example", {"traits": ["a", "b"], "title": "Example"}, None, "reply\n\nstored"),
    ('{"title":"Example"}', {"title": "Example"}, {"type": "example"}, "reply"),
])
async def test_cli_text_action_reports_card_or_result_message(body, params, card, display):
    cli = Replay([{"type": "text_delta", "delta": f"reply [ACTION:Example]{body}[/ACTION]"},
                  {"type": "stop", "usage": {"output_tokens": 2}}])
    execute = AsyncMock(return_value=('{"message":"stored"}', card))
    ctx = {"project_id": "sample"}
    events = [ev async for ev in QueryEngine(cli, SimpleNamespace(execute=execute)).run([], "", [], ctx)]
    execute.assert_awaited_once_with("example", params, ctx)
    done = events[-1]
    assert (done.full_text, done.final_action, done.total_tokens) == (display, card, 2)
    assert done.thinking_steps[0]["tool"] == "example"
    assert [e.action_data for e in events if type(e).__name__ == "ActionEvent"] == ([card] if card else [])


@pytest.mark.asyncio
async def test_failed_resume_does_not_consume_or_read_another_event():
    cli = Replay([{"type": "cli_resume_failed", "old_session_id": "old"},
                  {"type": "stop", "usage": {"output_tokens": 5}}])
    engine = QueryEngine(cli, SimpleNamespace())
    events = [ev async for ev in engine.run([], "", [], {})]
    assert [type(e).__name__ for e in events] == ["RoundStartEvent", "CliResumeFailedEvent"]
    assert events[-1].old_session_id == "old" and cli.closed
    assert (engine.budget.used_turns, engine.budget.used_tokens) == (0, 0)
