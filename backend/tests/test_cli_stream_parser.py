"""不用异步循环或供应商 CLI 即可回放协议帧。"""
import json
from pathlib import Path

from llm.cli.stream_parser import parse_stream_line


def test_recorded_frames_keep_tool_input_out_of_text():
    lines = (Path(__file__).parent / "fixtures/cli_stream/recorded_deltas.jsonl").read_text(encoding="utf-8").splitlines()
    text, events = "", []
    for line in lines:
        batch, usage = parse_stream_line(line, text)
        assert usage is None
        events.extend(batch)
        text += "".join(value for kind, value in batch if kind == "text")
    assert [kind for kind, _ in events] == ["thinking", "text"]
    assert text == events[-1][1] and text


def test_malformed_and_unknown_blocks_do_not_hide_following_content():
    assert parse_stream_line("not JSON", "") is None
    assert parse_stream_line("[]", "") is None
    frame = {"type": "assistant", "message": {"content": [None,
        {"type": "text", "text": "ab"}, {"type": "unsupported"},
        {"type": "text", "text": "abc"}, {"type": "text", "text": "abc"},
        {"type": "tool_use", "id": "t", "name": "preview", "input": {}},
    ]}}
    assert parse_stream_line(json.dumps(frame), "a") == ([
        ("text", "b"), ("text", "c"), ("tool_start", {"tool_use_id": "t", "name": "preview", "input": {}}),
    ], None)


def test_result_error_reports_usage_without_overwriting_existing_text():
    line = json.dumps({"type": "result", "is_error": True, "errors": ["invalid session"],
                       "usage": {"input_tokens": 3, "cache_read_input_tokens": 5, "output_tokens": 2}})
    usage = {"input_tokens": 8, "output_tokens": 2}
    assert parse_stream_line(line, "", "old") == ([("resume_failed", "old")], usage)
    assert parse_stream_line(line, "partial") == ([], usage)
