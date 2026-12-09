"""真实的流式生成器与临时 SQLite；只替换外部 Agent、工具和模型元数据。"""
import asyncio
import json
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import anyio
import pytest
import pytest_asyncio

from api import chat
from database import Database, db
from utils import now_iso


@pytest_asyncio.fixture(params=["project", "global"])
async def turn(request, monkeypatch):
    project = request.param == "project"
    pid, sid = ("studio" if project else "__global__"), "session-34"
    store = Database(":memory:")
    await store.connect()
    await store.init_tables()
    if project:
        await store.insert("projects", {"id": pid, "name": "绘本工作室",
                                       "created_at": now_iso(), "updated_at": now_iso()})
    monkeypatch.setattr(db, "_db", store._db)
    monkeypatch.setattr(db, "_write_lock", store._write_lock)
    spec = SimpleNamespace(project=project, events=[], calls=[], add=Mock(), finish=Mock(), pick=Mock(return_value=None))

    async def model(**kw):
        spec.calls.append(kw)
        for event in spec.events:
            if isinstance(event, asyncio.Event):
                event.set()
                await asyncio.Future()  # 模型正在等下一块，此时由请求任务取消。
            if isinstance(event, Exception):
                raise event
            yield event

    agent = SimpleNamespace(chat_stream=model, chat_global_stream=model)
    monkeypatch.setitem(sys.modules, "agent_registry", SimpleNamespace(get_registry=lambda: {"ChatAssistant": lambda: agent}))
    monkeypatch.setattr(chat, "_TOOL_LABELS_PY", {"Read": "读文件"})
    async def mcp():
        yield chat._sse("mcp_status", {"testing": True})
    monkeypatch.setattr(chat, "_stream_mcp_status_events", mcp)
    for name in ("_detect_and_handle_path", "_detect_open_project", "_detect_new_h5_project"):
        monkeypatch.setattr(chat, name, AsyncMock(return_value=None))
    monkeypatch.setattr(chat, "_snapshot_llm_meta", AsyncMock(return_value=dict(api_format=None, cli_type=None, llm_model=None)))
    monkeypatch.setattr(chat, "_cli_task_add", spec.add)
    monkeypatch.setattr(chat, "_cli_task_finish", spec.finish)
    monkeypatch.setattr(chat, "_pop_global_mcp_action", spec.pick)

    async def run(stop_at=None, **options):
        kw = dict(message="请核对草图", chat_session_id=sid, msg_group_key="client-tag", **options)
        source = (chat._chat_stream_generator(pid, {"id": pid}, {"sample": 1}, chat.ChatRequest(**kw))
                  if project else chat._global_chat_stream_generator(chat.GlobalChatRequest(**kw)))
        output = []
        async for block in source:
            name, data = block.decode().strip().split("\ndata: ", 1)
            output.append((name.removeprefix("event: "), json.loads(data)))
            if output[-1][0] == stop_at:
                await source.aclose()
                break
        spec.rows = await db.fetch_all("SELECT * FROM chat_messages WHERE session_id=? ORDER BY rowid", (sid,))
        spec.status = await db.fetch_one("SELECT last_status FROM chat_sessions WHERE id=?", (sid,))
        return output
    spec.run = run
    try:
        yield spec
    finally:
        await store.disconnect()


@pytest.mark.asyncio
async def test_text_tools_history_and_scope(turn):
    turn.events = [{"type": "context_memory", "count": 1, "memories": ["草图"]},
                   {"type": "round_start", "round": 1}, {"type": "thinking_delta", "delta": "先读"},
                   {"type": "tool_start", "tool": "Read", "input": {"path": "docs/board.md"}, "tool_use_id": "tool-1"},
                   {"type": "tool_done", "tool": "Read", "summary": "已读", "result": "实际内容", "tool_use_id": "tool-1"},
                   {"type": "thinking_delta", "delta": "核对"}, {"type": "thinking_done", "text": "已核对"},
                   {"type": "text_delta", "delta": "完成核对。"}, {"type": "message_done", "total_tokens": 37}]
    events = await turn.run(agent="DevAgent")
    assert [k for k, _ in events] == (["turn_begin", "agent_info", "mcp_status"] +
        (["context_memory"] if turn.project else []) +
        ["round_start", "thinking_delta", "tool_start", "tool_done", "thinking_delta", "thinking_done", "text_delta"] +
        (["text_delta"] if turn.project else []) + ["message_done"])
    args = turn.calls[0]
    tid = args["turn_id"]
    assert tid.startswith("TURN") and tid == events[0][1]["turn_id"]
    assert ("project_context" in args) == turn.project and ("projects_brief" in args) != turn.project
    assert [r["role"] for r in turn.rows] == ["user", "assistant"] and all(r["turn_id"] == tid for r in turn.rows)
    reply = turn.rows[-1]
    assert ("docs/board.md" in reply["content"]) == turn.project
    assert json.loads(reply["action_data"])["agent"] == "DevAgent"
    group, = json.loads(reply["thinking_json"])
    assert [e["type"] for e in group["events"]] == ["thinking", "tool", "thinking"]
    assert group["events"][0]["text"] == "先读" and group["reasoning"] == "已核对"
    step, = group["steps"]
    tool = dict(events)["tool_done"]
    assert tool["task_id"] == step["task_id"] == "tool-1"
    assert ("result" in tool) == ("result" in step) == turn.project
    assert turn.add.call_args.kwargs["project_id"] == ("studio" if turn.project else "")
    assert turn.add.call_args.kwargs["session_key"] == tid
    turn.finish.assert_called_once_with("tool-1", "实际内容", 0, True)
    assert dict(events)["message_done"] == dict(rounds=1, stop_reason="end_turn", total_tokens=37, msg_id=reply["id"], turn_id=tid)
    assert turn.status["last_status"] == "completed"


@pytest.mark.asyncio
async def test_tool_error_keeps_task_identity_and_failure_in_history(turn):
    from agents.chat_stream_events import payload
    from query_engine.events import ToolErrorEvent

    failure = payload(ToolErrorEvent(tool="Read", error="样本不存在", duration_ms=3, tool_use_id="failed-read"))
    turn.events = [{"type": "round_start", "round": 1}, failure, {"type": "text_delta", "delta": "找不到文件"},
                   {"type": "message_done"}]
    events = dict(await turn.run())
    assert events["tool_done"]["task_id"] == "failed-read"
    assert events["tool_done"]["success"] is False
    group, = json.loads(turn.rows[-1]["thinking_json"])
    assert group["steps"][0]["success"] is False
    turn.finish.assert_called_once_with("failed-read", "样本不存在", 3, False)


@pytest.mark.asyncio
async def test_terminal_stream_closes_tools_without_a_result(turn):
    turn.events = [{"type": "tool_start", "tool": "Read", "input": {}, "tool_use_id": "unfinished"},
                   {"type": "error", "message": "模型断开"}]
    await turn.run()
    task_id, result, duration, success = turn.finish.call_args.args
    assert task_id == "unfinished" and "未返回" in result and duration >= 0 and success is False


@pytest.mark.asyncio
async def test_stream_exception_does_not_turn_into_success(turn):
    turn.events = [{"type": "text_delta", "delta": "未完成的草图"}, RuntimeError("样本中断")]
    events = await turn.run()
    assert events[-1] == ("error", {"message": "样本中断"})
    assert [r["content"] for r in turn.rows if r["role"] == "assistant"] == (["未完成的草图"] if turn.project else [])
    assert turn.status["last_status"] == "poisoned"
    assert await chat._load_session_history("session-34", turn.rows[0]["project_id"]) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("event", "message"), [({"type": "error", "message": "样本错误"}, "样本错误"),
                                                 ({"type": "budget_exceeded", "reason": "轮次"}, "已达到对话限制：轮次")])
async def test_terminal_error(turn, event, message):
    turn.events = [event, {"type": "text_delta", "delta": "不应继续"}]
    assert (await turn.run())[-1] == ("error", {"message": message})
    assert [r["content"] for r in turn.rows if r["role"] == "assistant"] == ["⚠️ " + message]
    assert (turn.status["last_status"] == "error") == turn.project


@pytest.mark.asyncio
async def test_natural_end(turn):
    turn.events = [{"type": "text_delta", "delta": "已有文字"}]
    events = await turn.run()
    assert events[-1] == ("text_delta", {"delta": "已有文字"})
    assert [r["content"] for r in turn.rows if r["role"] == "assistant"] == ["已有文字"]


@pytest.mark.asyncio
async def test_shortcut_bypasses_model(turn, monkeypatch):
    card = {"type": "open_project", "project_id": "studio"}
    monkeypatch.setattr(chat, "_detect_and_handle_path", AsyncMock(return_value=card))
    assert await turn.run() == [("action", card), ("message_done", {"rounds": 0, "full_text": "", "final_action": card})]
    assert not turn.calls and [r["role"] for r in turn.rows] == ([] if turn.project else ["user"])


@pytest.mark.asyncio
async def test_action_on_completion(turn):
    card = {"type": "sample_action"}
    turn.pick.return_value = card
    turn.events = [{"type": "message_done"}]
    events = await turn.run()
    assert [body for kind, body in events if kind == "action"] == ([] if turn.project else [card])
    assert turn.pick.call_count == (0 if turn.project else 1)
    assert turn.rows[-1]["content"] == "操作已完成。"


@pytest.mark.asyncio
async def test_close_after_error_event_keeps_warning(turn):
    turn.events = [{"type": "error", "message": "配额不足"}]
    await turn.run(stop_at="error")
    replies = [row["content"] for row in turn.rows if row["role"] == "assistant"]
    assert replies == ["⚠️ 配额不足"]
    if turn.project:
        assert turn.status["last_status"] == "error"


@pytest.mark.asyncio
async def test_close_during_text_never_saves_success(turn):
    turn.events = [{"type": "text_delta", "delta": "未发完"}, {"type": "message_done"}]
    await turn.run(stop_at="text_delta")
    replies = [row["content"] for row in turn.rows if row["role"] == "assistant"]
    assert replies == (["未发完"] if turn.project else [])
    if turn.project:
        assert turn.status["last_status"] == "poisoned"


@pytest.mark.asyncio
async def test_exception_before_text_and_subsequent_turn(turn):
    turn.events = [RuntimeError("尚未输出")]
    await turn.run()
    replies = [row["content"] for row in turn.rows if row["role"] == "assistant"]
    assert replies == (["（对话异常中断）"] if turn.project else [])
    assert turn.status["last_status"] == "poisoned"

    turn.events = [{"type": "text_delta", "delta": "重新核对完成。"}, {"type": "message_done"}]
    await turn.run()
    initial, retry = turn.calls
    assert retry["turn_id"] != initial["turn_id"] and retry["history"] == []
    assert turn.status["last_status"] == "completed"
    assert turn.rows[-1]["content"] == "重新核对完成。"

@pytest.mark.asyncio
async def test_cancel_request_while_waiting_for_model(turn):
    waiting = asyncio.Event()
    turn.events = [{"type": "text_delta", "delta": "还在生成"}, waiting]
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(turn.run)
        await asyncio.wait_for(waiting.wait(), timeout=5)
        tasks.cancel_scope.cancel()

    rows = await db.fetch_all("SELECT role, content FROM chat_messages WHERE session_id=?", ("session-34",))
    replies = [r["content"] for r in rows if r["role"] == "assistant"]
    assert replies == (["还在生成"] if turn.project else [])
    if turn.project:
        session = await db.fetch_one("SELECT last_status FROM chat_sessions WHERE id=?", ("session-34",))
        assert session["last_status"] == "poisoned"
