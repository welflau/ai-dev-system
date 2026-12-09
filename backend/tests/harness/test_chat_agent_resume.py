"""真实助手流入口，QueryEngine 用离线事件回放，包括第二次流的关闭行为。"""
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio

from agents import chat_assistant as agent
from database import Database
from repositories import chat_resume
from query_engine.events import (ActionEvent, CliResumeFailedEvent, CliSessionIdEvent, ErrorEvent,
                                 MessageDoneEvent, RoundStartEvent, TextDeltaEvent, ToolDoneEvent, ToolStartEvent)


@pytest_asyncio.fixture
async def store(monkeypatch):
    data = Database(":memory:")
    await data.connect()
    try:
        await data.init_tables()
        monkeypatch.setattr(agent, "db", data)
        monkeypatch.setattr(agent, "get_session_flag", lambda *args: None)
        monkeypatch.setattr(agent, "create_query_budget", lambda **kwargs: None)
        yield data
    finally:
        await data.disconnect()


async def add_session(store, owner, cli="old"):
    await store.insert("chat_sessions", dict(id="conversation", project_id=owner, cli_session_id=cli,
                       title="离线会话", created_at="0", updated_at="0"))


def run(scope):
    target = agent.ChatAssistantAgent(llm_client=SimpleNamespace(model="fixture", api_format="cli"))
    target._assemble_messages = AsyncMock(return_value=[])
    target._exposed_tool_schemas = Mock(return_value=[])
    target._get_mcp_schemas = AsyncMock(return_value=[])
    target._build_system_prompt = AsyncMock(return_value="项目")
    target._match_preset_suggestions = lambda _: []
    target._build_global_system_prompt = lambda *_: "全局"
    if scope == "p":
        return target.chat_stream("你好", [], [], {"id": "p", "mode": "manual"}, {}, session_id="conversation")
    return target.chat_global_stream("你好", [], [], [], session_id="conversation")


def replay(monkeypatch, event_lists, hooks=None):
    attempts, closed = [], []
    def make(**kwargs):
        index = len(attempts)
        attempts.append(kwargs["resume_session_id"])
        async def events(*_):
            try:
                if hooks:
                    await hooks(index, kwargs)
                for ev in event_lists[index]:
                    yield ev
            finally:
                closed.append(index)
        return SimpleNamespace(run=events)
    monkeypatch.setattr(agent, "create_query_loop", make)
    return attempts, closed


@pytest.mark.parametrize("scope", ["p", None])
@pytest.mark.asyncio
async def test_expired_resume_forwards_tool_action_and_terminal_events(store, monkeypatch, scope):
    await add_session(store, scope)
    card = {"type":"confirm_requirement"}
    complete = MessageDoneEvent("", [], card, 1, 23)
    attempts, closed = replay(monkeypatch, [[CliResumeFailedEvent("old"), TextDeltaEvent("过时")], [
        CliSessionIdEvent("new"), RoundStartEvent(1), ToolStartEvent("lookup",{},"t"),
        ToolDoneEvent("lookup","ok","",1.8,"found","t"), ActionEvent(card), TextDeltaEvent("完成"), complete]])
    events = [e async for e in run(scope)]
    assert attempts == ["old",""] and closed == [0,1]
    assert [e["type"] for e in events] == ["round_start","tool_start","tool_done","action","text_delta","message_done"]
    assert events[2]["tool_use_id"] == "t" and events[3]["payload"] == card and events[-1]["total_tokens"] == 23
    assert await chat_resume.read(store, scope, "conversation") == "new"


@pytest.mark.asyncio
async def test_foreign_session_never_resumed_or_replaced(store,monkeypatch):
    await add_session(store, "other")
    attempts, _ = replay(monkeypatch, [[CliSessionIdEvent("foreign"), ErrorEvent("离线失败")]])
    assert [e async for e in run("p")] == [{"type":"error","message":"离线失败"}]
    assert attempts == [""] and await chat_resume.read(store,"other","conversation") == "old"


@pytest.mark.asyncio
async def test_late_retry_cannot_clear_or_replace_newer_session(store, monkeypatch):
    await add_session(store, None)
    async def update(index, _):
        if index == 0:
            assert await chat_resume.replace(store, None, "conversation", "old", "concurrent")
    replay(monkeypatch, [[CliResumeFailedEvent("old")], [CliSessionIdEvent("late"), ErrorEvent("离线失败")]], update)
    assert [e async for e in run(None)] == [{"type":"error","message":"离线失败"}]
    assert await chat_resume.read(store,None,"conversation") == "concurrent"


@pytest.mark.asyncio
async def test_disconnect_closes_retry_and_wont_start_third_engine(store,monkeypatch):
    await add_session(store, None)
    attempts, closed = replay(monkeypatch, [[CliResumeFailedEvent("old")], [TextDeltaEvent("半句"), CliResumeFailedEvent("")]])
    stream = run(None)
    assert (await anext(stream))["delta"] == "半句"
    await stream.aclose()
    assert attempts == ["old",""] and closed == [0,1]


@pytest.mark.asyncio
async def test_concurrent_manual_turns_report_only_their_own_files(store,monkeypatch):
    await add_session(store,"p", "")
    done = MessageDoneEvent("",[],None,1,0)
    async def record(index, kwargs):
        executor = kwargs["tool_executor"]._inner
        agent._record_file_change("write_file", {"path":str(index)+".txt"}, executor.changed_files)
    replay(monkeypatch, [[TextDeltaEvent("first"),done],[TextDeltaEvent("second"),done]], record)
    first, second = run("p"), run("p")
    await anext(first)
    await anext(second)
    # 按后进先出关闭，模拟两个独立在途轮次。
    b = [e async for e in second]
    a = [e async for e in first]
    assert "0.txt" in a[0]["delta"] and "1.txt" not in a[0]["delta"]
    assert "1.txt" in b[0]["delta"] and "0.txt" not in b[0]["delta"]
    assert a[-1]["type"] == b[-1]["type"] == "message_done"
