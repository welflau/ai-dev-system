"""在真正的 CLI 流入口回放离线输出，不运行供应商程序或连接业务数据库。"""
import asyncio
import base64
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

import llm_client as lc
from database import db
from events import event_manager

pytestmark = pytest.mark.asyncio
FIXTURE = Path(__file__).parent / "fixtures/cli_stream/recorded_deltas.jsonl"
MESSAGES = [{"role": "user", "content": "核对字幕时长"}]


def ndjson(*objects):
    return b"".join((json.dumps(obj, ensure_ascii=False) + "\n").encode() for obj in objects)


@pytest.fixture
def replay(monkeypatch, tmp_path):
    for key in ("_LIVE_CLI_PROCS", "_ABORT_EVENTS", "_TICKET_LIVE_STREAM"):
        monkeypatch.setattr(lc, key, {})
    monkeypatch.setattr(lc, "_ABORTED_TICKETS", set())
    monkeypatch.setattr(lc, "_llm_ctx", type(lc._llm_ctx)())
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(event_manager, "publish_to_project", AsyncMock())
    monkeypatch.setattr(db, "fetch_one", AsyncMock(return_value={"git_repo_path": str(tmp_path)}))

    def setup(stdout=b"", *, stderr=b"", mode="codebuddy", open_stdout=False, ticket=False, line_limit=65536):
        client = lc.LLMClient(config={"api_format": "cli", "cli_type": mode, "cli_cmd": "offline-replay",
                                      "cli_model": "sample", "cli_timeout": 5})
        save = AsyncMock()
        monkeypatch.setattr(client, "_save_conversation", save)
        monkeypatch.setattr(client, "_resolve_cmd", lambda *args: ["offline-replay"])
        monkeypatch.setattr(client, "_build_settings_args", lambda *args: ([], None))
        if ticket:
            lc.set_llm_context(project_id="studio", ticket_id="TK-replay", agent_type="ChatAssistant")
        proc = SimpleNamespace(stdout=asyncio.StreamReader(limit=line_limit), stderr=asyncio.StreamReader(), returncode=None,
                               stdin=SimpleNamespace(write=Mock(), drain=AsyncMock(), close=Mock()),
                               communicate=AsyncMock(return_value=(stdout, stderr)))
        proc.stdout.feed_data(stdout)
        if not open_stdout:
            proc.stdout.feed_eof()
        proc.stderr.feed_data(stderr)
        proc.stderr.feed_eof()

        async def start(*args, cwd, **kwargs):
            proc.args, proc.cwd = args, cwd
            return proc

        async def kill(target):
            assert target is proc
            proc.returncode = -9
            proc.stdout.feed_eof()

        async def wait():
            assert proc.stdout.at_eof() or mode == "custom"
            proc.returncode = 0
            return 0

        proc.wait = wait
        monkeypatch.setattr(asyncio, "create_subprocess_exec", start)
        monkeypatch.setattr(lc, "_kill_cli_proc_tree", kill)
        return client, proc, save
    return setup


async def test_agy_project_stream_uses_scoped_tools_and_reports_denial(replay):
    sid = "agy-project-session"

    def response(ident, **result):
        return {"jsonrpc": "2.0", "id": ident, "result": result}

    def update(**fields):
        return {"method": "session/update", "params": {"sessionId": sid, "update": fields}}

    def permission(ident, call, name, data):
        return {"id": ident, "method": "session/request_permission", "params": {"sessionId": sid,
            "options": [{"kind": "allow_once", "optionId": "ok"}, {"kind": "reject_once", "optionId": "no"}],
            "toolCall": {"toolCallId": call, "name": name, "rawInput": data}}}

    find = "mcp_ads_project_files_find_project_files"
    client, proc, _ = replay(ndjson(
        response(1), response(2, sessionId=sid), response(3),
        update(sessionUpdate="tool_call", toolCallId="search", name=find, status="pending"),
        permission(101, "search", find, {"pattern": "ABP_*.uasset"}),
        update(sessionUpdate="tool_call_update", toolCallId="search", status="completed", rawOutput="Content/ABP_Main.uasset"),
        permission(102, "read", "run_command", {"CommandLine": "p4 opened ..."}),
        update(sessionUpdate="tool_call", toolCallId="write", name="run_command", status="pending"),
        permission(103, "write", "run_command", {"CommandLine": "p4 opened ...; p4 submit"}),
        update(sessionUpdate="tool_call_update", toolCallId="write", status="failed"),
        update(sessionUpdate="tool_call_update", toolCallId="write", status="failed"),
        update(sessionUpdate="agent_message_chunk", content={"type": "text", "text": "Content/ABP_Main.uasset"}),
        response(4, stopReason="end_turn", usage={"inputTokens": 13, "outputTokens": 3}),
    ), mode="agy")
    lc.set_llm_context(project_id="studio", agent_type="ChatAssistant", action="chat_stream")
    events = [event async for event in client._call_cli_stream(MESSAGES, 0.0, 1024)]
    writes = [json.loads(call.args[0]) for call in proc.stdin.write.call_args_list]
    assert proc.args[-1] == "acp"
    assert writes[1]["params"]["mcpServers"][0]["args"][-1] == proc.cwd
    assert [item["result"]["outcome"]["optionId"] for item in writes if item["id"] in (101, 102, 103)] == ["ok", "ok", "no"]
    assert [item.get("success", True) for item in events if item["type"] == "cli_tool_result"] == [True, False]
    assert [item["delta"] for item in events if item["type"] == "text_delta"] == ["Content/ABP_Main.uasset"]
    assert events[-1]["usage"] == {"input_tokens": 13, "output_tokens": 3}


async def collect(client, **options):
    return [e async for e in client._call_cli_stream(MESSAGES, 0.4, 100, **options)]


async def test_codebuddy_chat_passes_current_images_to_read_and_cleans_them_up(replay):
    client, proc, _ = replay(ndjson({"type": "result", "result": "read attachments"}))
    lc.set_llm_context(project_id="studio", agent_type="ChatAssistant", action="chat_stream")

    def image(raw, mime):
        return {"type": "image", "source": {
            "type": "base64", "media_type": mime, "data": base64.b64encode(raw).decode(),
        }}

    first, second = b"image fixture no. 1", b"image fixture no. 2"
    messages = [
        {"role": "system", "content": "project instructions"},
        {"role": "user", "content": [image(b"previous image", "image/png")]},
        {"role": "user", "content": [image(first, "image/png"), image(second, "image/jpeg")]},
    ]
    attached_dirs = []

    def inspect_stdin(data):
        folder = Path(proc.args[proc.args.index("--add-dir") + 1])
        attached_dirs.append(folder)
        assert folder != Path(proc.cwd)
        assert {p.name: p.read_bytes() for p in folder.iterdir()} == {
            "attachment-1.png": first, "attachment-2.jpg": second,
        }
        prompt = data.decode()
        assert "<ads_context>\nproject instructions\n</ads_context>" in prompt
        assert "Read" in prompt
        for path in folder.iterdir():
            assert str(path) in prompt
        assert base64.b64encode(first).decode() not in prompt

    proc.stdin.write.side_effect = inspect_stdin
    events = [e async for e in client._call_cli_stream(messages, 0.4, 100, resume_session_id="old")]
    assert "--resume" in proc.args
    assert [e["delta"] for e in events if e["type"] == "text_delta"] == ["read attachments"]
    assert len(attached_dirs) == 1 and not attached_dirs[0].exists()


@pytest.mark.parametrize("open_stdout", [True, False])
async def test_agy_missing_resume_on_stderr_requests_a_retry(replay, open_stdout):
    client, _, _ = replay(stderr=b'error: conversation "old" not found\n', mode="agy", open_stdout=open_stdout)
    *events, stop = await collect(client, resume_session_id="old")
    assert events == [{"type": "cli_resume_failed", "old_session_id": "old"}]
    assert stop["type"] == "stop"


def agy_step(index, state, step_type, **data):
    return {"event": "step_update", "step_update": {"step_index": index, "state": state,
                                                     "step_type": step_type, **data}}


async def test_agy_resume_keeps_only_this_turn_usage_and_separates_tools(replay):
    tool = {"name": "read_file", "parameters": {"Path": "example.md"}}
    client, proc, _ = replay(ndjson(
        {"event": "init", "conversation_id": "old"},
        agy_step(8, "DONE", "agent_response", usage={"input_tokens": 5, "output_tokens": 1}),
        agy_step(9, "ACTIVE", "tool", tool_info=tool),
        agy_step(9, "DONE", "tool", tool_info={**tool, "output": "3 lines"}),
        agy_step(10, "ACTIVE", "agent_response", text_delta="继续"),
        agy_step(10, "DONE", "agent_response", text_delta="。",
                 usage={"input_tokens": 7, "cache_read_tokens": 3, "output_tokens": 2}),
        {"event": "result", "result": {"status": "SUCCESS", "response": "继续。",
                                        "usage": {"input_tokens": 300, "output_tokens": 40}}},
    ), mode="agy")
    *events, stop = await collect(client, resume_session_id="old")
    tool_id = events[1]["tool_use_id"]
    assert events == [
        {"type": "cli_session_id", "session_id": "old"},
        {"type": "cli_tool_start", "tool_use_id": tool_id, "name": "read_file", "input": {"Path": "example.md"}},
        {"type": "cli_tool_result", "tool_use_id": tool_id, "result": "3 lines"},
        {"type": "text_delta", "delta": "继续"},
        {"type": "text_delta", "delta": "。"},
    ]
    assert stop["usage"] == {"input_tokens": 15, "output_tokens": 3}
    assert proc.args[-2:] == ("--resume", "old")
    assert "--print=" in proc.args and "核对字幕时长" not in proc.args
    frame = json.loads(proc.stdin.write.call_args.args[0])
    assert frame == {"event": "user", "message": {"role": "user", "content": [
        {"type": "text", "text": "核对字幕时长"},
    ]}}


async def test_agy_denied_command_finishes_its_background_task(replay):
    command = {"name": "run_command", "parameters": {"CommandLine": "p4 submit"}}
    client, _, _ = replay(ndjson(
        agy_step(1, "ACTIVE", "tool", tool_info=command),
        agy_step(1, "ERROR", "tool", tool_info=command),
        {"event": "result", "result": {"status": "SUCCESS"}},
    ), mode="agy", stderr=b'jetski: headless mode cannot prompt for, so it was auto-denied.\n')
    start, end, error, _ = await collect(client)
    assert start["type"] == "cli_tool_start" and end["type"] == "cli_tool_result"
    assert start["tool_use_id"] == end["tool_use_id"] and end["success"] is False
    assert "拒绝了命令" in error["delta"]


async def test_agy_missing_conversation_signals_recovery(replay):
    client, _, _ = replay(ndjson({"event": "result", "result": {
        "status": "ERROR", "error": 'conversation "old" not found',
    }}), mode="agy")
    assert (await collect(client, resume_session_id="old"))[0] == {
        "type": "cli_resume_failed", "old_session_id": "old",
    }


async def test_agy_plain_call_returns_final_response_and_usage_without_double_recording(replay):
    client, _, save = replay(ndjson({"event": "result", "result": {
        "status": "SUCCESS", "response": "完成", "usage": {"input_tokens": 8, "output_tokens": 2},
    }}), mode="agy")
    assert await client._chat(MESSAGES) == "完成"
    save.assert_awaited_once()
    assert save.await_args.args[2] == {"input_tokens": 8, "output_tokens": 2}


async def test_public_cli_stream_accepts_positional_resume_and_timeout(replay):
    client, proc, _ = replay(ndjson({"type": "result", "result": "continued"}))
    events = [ev async for ev in client.stream_cli_round(MESSAGES, 0.4, 100, "previous-session", 2)]
    assert proc.args[-2:] == ("--resume", "previous-session")
    assert {"type": "text_delta", "delta": "continued"} in events
    assert events[-1]["type"] == "stop"


@pytest.mark.parametrize("remaining", [0, -0.1])
async def test_public_cli_stream_does_not_prepare_an_expired_call(replay, monkeypatch, remaining):
    client, _, save = replay()
    prepare = AsyncMock(side_effect=AssertionError("an expired call must not prepare a CLI"))
    monkeypatch.setattr("llm.cli.invocation.prepare_cli", prepare)
    events = [ev async for ev in client.stream_cli_round(MESSAGES, 0.4, 100, timeout_override=remaining)]
    assert events == [{"type": "cli_timeout", "timeout": 0, "partial_text": ""}]
    prepare.assert_not_awaited()
    save.assert_not_awaited()


async def test_recorded_frames_tools_and_usage_arrive_in_order(replay, tmp_path):
    prefix = ndjson({"type": "system", "subtype": "init", "session_id": "sample-id"})
    suffix = ndjson(
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "建议三秒。"},
            {"type": "tool_use", "name": "lookup", "id": "sample-tool", "input": {"scene": 1}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "sample-tool",
            "content": [{"type": "text", "text": "待试读"}]}]}},
        {"type": "result", "usage": {"input_tokens": 3, "cache_read_input_tokens": 5, "output_tokens": 4},
         "total_cost_usd": 0.0012})
    client, proc, save = replay(prefix + b"not a frame\n" + FIXTURE.read_bytes() + suffix, ticket=True)
    *events, stop = await collect(client)
    assert events == [
        {"type": "cli_session_id", "session_id": "sample-id"},
        {"type": "thinking_delta", "delta": "检查分镜。"},
        {"type": "text_delta", "delta": "建议三秒。"},
        {"type": "cli_tool_start", "tool_use_id": "sample-tool", "name": "lookup", "input": {"scene": 1}},
        {"type": "cli_tool_result", "tool_use_id": "sample-tool", "result": "待试读"},
    ]
    usage = {"input_tokens": 8, "output_tokens": 4, "cost_usd": 0.0012}
    assert stop["type"] == "stop" and stop["usage"] == usage
    save.assert_awaited_once_with(MESSAGES, "建议三秒。", usage, stop["duration_ms"])
    assert str(tmp_path) == proc.cwd and "核对字幕时长".encode() in proc.stdin.write.call_args.args[0]
    proc.stdin.close.assert_called_once()
    assert not lc.ticket_has_live_cli("TK-replay")


async def test_cursor_cumulative_text_is_not_repeated(replay):
    def text_frame(s):
        return {"type": "assistant", "message": {"content": [{"type": "text", "text": s}]}}
    client, proc, save = replay(ndjson({"type": "thinking", "subtype": "delta", "text": "看字幕"},
                                       text_frame("片头"), text_frame("片头三秒"), text_frame("片头三秒"),
                                       text_frame("待验证。")), mode="cursor")
    events = await collect(client)
    assert [(e["type"], e["delta"]) for e in events[:-1]] == [
        ("thinking_delta", "看字幕"), ("text_delta", "片头"), ("text_delta", "三秒"), ("text_delta", "待验证。")]
    assert save.await_args.args[1] == "片头三秒待验证。"
    assert "核对字幕时长" in proc.args[-1]
    proc.stdin.write.assert_not_called()


async def test_malformed_blocks_do_not_drop_sibling_text_or_later_usage(replay):
    frames = ndjson([], {"type": "assistant", "message": {"content": [
        None, {"type": "text", "text": "已读"}, {"type": "text", "text": 9},
        {"type": "text", "text": "已读两行"}]}},
        {"type": "result", "usage": {"output_tokens": 2}})
    client, _, save = replay(frames)
    first, second, stop = await collect(client)
    assert [first, second] == [{"type": "text_delta", "delta": "已读"},
                               {"type": "text_delta", "delta": "两行"}]
    assert stop["usage"] == {"input_tokens": 0, "output_tokens": 2}
    assert save.await_args.args[1:3] == ("已读两行", stop["usage"])


@pytest.mark.parametrize("split", [False, True])
async def test_overlong_stdout_record_does_not_hide_following_result(replay, split):
    # 真实 asyncio.StreamReader，小缓冲模拟大工具结果；无换行尾帧也应处理。
    tail = ndjson({"type": "result", "result": "after limit", "usage": {"output_tokens": 1}}).rstrip(b"\n")
    client, proc, save = replay(b"x" * 160, line_limit=96, open_stdout=True)
    if split:
        overrun = asyncio.Event()
        readuntil = proc.stdout.readuntil

        async def observe_read(*args):
            try:
                return await readuntil(*args)
            except asyncio.LimitOverrunError:
                overrun.set()
                raise

        proc.stdout.readuntil = observe_read
        run = asyncio.create_task(collect(client))
        await asyncio.wait_for(overrun.wait(), timeout=2)
    proc.stdout.feed_data(b"x" * 160 + b"\n" + tail)
    proc.stdout.feed_eof()
    events = await run if split else await collect(client)
    assert events[0] == {"type": "text_delta", "delta": "after limit"}
    assert events[-1]["usage"] == {"input_tokens": 0, "output_tokens": 1}
    assert save.await_args.args[1] == "after limit"


@pytest.mark.parametrize("obj", [
    {"type": "error", "error": "session not found"},
    {"type": "result", "is_error": True, "result": "No conversation found"},
])
async def test_expired_session_reports_old_id(replay, obj):
    client, proc, _ = replay(ndjson(obj))
    notice, stop = await collect(client, resume_session_id="old-id")
    assert notice == {"type": "cli_resume_failed", "old_session_id": "old-id"}
    assert proc.args[-2:] == ("--resume", "old-id")
    assert stop["type"] == "stop"


async def test_timeout_after_text_keeps_partial_answer(replay):
    client, proc, save = replay(ndjson({"type": "assistant", "message": {"content": [
        {"type": "text", "text": "未完成"}]}}), open_stdout=True)
    # 先确认第一帧，再等待同一次调用的剩余时限。无需启动/杀掉操作系统进程。
    stream = client._call_cli_stream(MESSAGES, 0.4, 100, timeout_override=.2)
    assert await anext(stream) == {"type": "text_delta", "delta": "未完成"}
    notice, stop = [e async for e in stream]
    assert notice == {"type": "cli_timeout", "timeout": .2, "partial_text": "未完成"}
    assert proc.returncode == -9 and stop["type"] == "stop" and save.await_args.args[1] == "未完成"


def _text_frame(text):
    return ndjson({"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}})


async def test_output_resets_idle_clock(replay):
    """每隔一会就有输出不算卡死：总时长超过 idle 也照常读完，不触发超时。"""
    client, proc, _ = replay(_text_frame("alpha"), open_stdout=True)
    client.cli_timeout = 0.4

    async def drip():
        for text in ("beta", "gamma"):
            await asyncio.sleep(0.25)
            proc.stdout.feed_data(_text_frame(text))
        proc.stdout.feed_eof()

    drip_task = asyncio.create_task(drip())
    events = await collect(client)
    await drip_task
    assert [e["delta"] for e in events if e["type"] == "text_delta"] == ["alpha", "beta", "gamma"]
    assert not [e for e in events if e["type"] == "cli_timeout"]
    assert proc.returncode == 0 and events[-1]["type"] == "stop"


async def test_silence_past_idle_limit_times_out(replay):
    """输出停了超过 cli_timeout 才判超时；没有调用方预算时报的就是这个值。"""
    client, proc, _ = replay(_text_frame("未完成"), open_stdout=True)
    client.cli_timeout = 0.2
    first, notice, stop = await collect(client)
    assert first == {"type": "text_delta", "delta": "未完成"}
    assert notice == {"type": "cli_timeout", "timeout": 0.2, "partial_text": "未完成"}
    assert proc.returncode == -9 and stop["type"] == "stop"


async def test_closing_stream_reaps_process_before_forgetting_ticket(replay):
    client, proc, _ = replay(ndjson({"type": "result", "result": "partial"}), open_stdout=True, ticket=True)
    stream = client._call_cli_stream(MESSAGES, 0.4, 100)
    assert (await anext(stream))["delta"] == "partial"
    assert lc.ticket_has_live_cli("TK-replay")
    await stream.aclose()
    assert proc.returncode == -9 and not lc.ticket_has_live_cli("TK-replay")


async def test_ticket_feed_failure_does_not_truncate_chat_or_usage(replay):
    chunks = ["a" * 60, "tail"]
    frames = [{"type": "stream_event", "event": {"type": "content_block_delta",
               "delta": {"type": "text_delta", "text": text}}} for text in chunks]
    client, _, save = replay(ndjson(*frames, {"type": "result", "usage": {"output_tokens": 8}}), ticket=True)
    event_manager.publish_to_project.side_effect = RuntimeError("offline notification")
    events = await collect(client)
    assert [e["delta"] for e in events if e["type"] == "text_delta"] == chunks
    assert events[-1]["usage"]["output_tokens"] == 8
    assert save.await_args.args[1] == "".join(chunks)
    assert lc.get_ticket_live_stream("TK-replay") == "".join(chunks) + "\n"


@pytest.mark.parametrize("mode", ["custom", "codebuddy"])
async def test_stderr_without_text_is_visible(replay, mode):
    client, _, save = replay(stderr=b"sample unavailable\n", mode=mode)
    error, stop = await collect(client)
    assert error == {"type": "text_delta", "delta": "[CLI错误] sample unavailable"}
    assert stop["type"] == "stop" and save.await_args.args[1] == error["delta"]


@pytest.mark.parametrize("stream", [False, True])
async def test_prompt_argument_follows_settings_and_temp_files_are_cleaned(replay, tmp_path, monkeypatch, stream):
    client, proc, _ = replay(ndjson({"type": "result", "result": "sample"}), mode="cursor")
    settings, prompt = tmp_path / "fixture-settings", tmp_path / "fixture-prompt"
    settings.touch()
    prompt.touch()
    monkeypatch.setattr(client, "_build_settings_args", lambda *args: (["--settings", "fixture"], str(settings)))
    monkeypatch.setattr(client, "_prepare_prompt_arg", lambda *args: ("fixture argument", str(prompt)))
    if stream:
        await collect(client, resume_session_id="old")
        assert proc.args[-5:] == ("--resume", "old", "--settings", "fixture", "fixture argument")
    else:
        await client._call_cli(MESSAGES, 0.4, 100)
        assert proc.args[-3:] == ("--settings", "fixture", "fixture argument")
    assert not settings.exists() and not prompt.exists()
