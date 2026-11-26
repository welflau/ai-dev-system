"""用实际 PM 群聊调用观察 SSE 前的增量和完整答复，模型仅提供分片样本。"""
import asyncio
import json
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from api import chat


async def cli_reply(monkeypatch, chunks):
    queue = asyncio.Queue()
    pieces = []

    async def stream(*_):
        yield {"type": "thinking_delta", "delta": "单独的思考事件"}
        assert queue.get_nowait()["kind"] == "thinking"
        for chunk in chunks:
            yield {"type": "text_delta", "delta": chunk}
            new = []
            while not queue.empty():
                event = queue.get_nowait()
                assert (event["agent"], event["kind"]) == ("DevAgent", "content")
                new.append(event["delta"])
            pieces.append("".join(new))

    mock = SimpleNamespace(get_effective_llm_client=AsyncMock(return_value=SimpleNamespace(
        api_format="cli", _call_cli_stream=stream)), set_llm_context=Mock(), clear_llm_context=Mock())
    monkeypatch.setitem(sys.modules, "llm_client", mock)
    name, result = await chat._pm_call_agent_stream(None, "studio", "DevAgent", {}, {}, "试拍", "", queue, "t")
    assert name == "DevAgent"
    mock.clear_llm_context.assert_called_once()
    return pieces, result


@pytest.mark.asyncio
@pytest.mark.parametrize("step", [1, 3, 11, 1000])
async def test_escaped_draft_matches_final_for_chunk_boundaries(monkeypatch, step):
    public = '第一行："开场"\\镜头/\n第二行\t🎬'
    raw = json.dumps({"public_message": public, "thought": "记录", "blackboard_writes": []})
    chunks = [raw[i:i+step] for i in range(0, len(raw), step)]
    deltas, result = await cli_reply(monkeypatch, chunks)
    assert "".join(deltas) == result["public_message"] == public
    for piece in deltas:
        piece.encode("utf8")  # 每一条 SSE 必须可单独编码，不能发半个代理对。


@pytest.mark.asyncio
async def test_only_top_level_public_field_streams_before_reply_finishes(monkeypatch):
    chunks = ['```json\n{"metadata":[{"public_message":"样本备注"}],',
              '"thought":"public_message", "public_mes', 'sage": "开场', '采用远景',
              '","blackboard_writes":[]}\n```']
    pieces, result = await cli_reply(monkeypatch, chunks)
    assert pieces == ["", "", "开场", "采用远景", ""]
    assert result["public_message"] == "开场采用远景"


@pytest.mark.asyncio
@pytest.mark.parametrize(("raw", "expected"), [("  直接说结论  ", "直接说结论"), ("", None),
                                             ('{"public_message":', '{"public_message":')])
async def test_cli_final_fallback(monkeypatch, raw, expected):
    deltas, result = await cli_reply(monkeypatch, [raw])
    assert not any(deltas) and result == expected


@pytest.mark.parametrize(("data", "result"), [
    ({"public_message": "  好  ", "thought": "  确认  ", "blackboard_writes": [{"op": "add"}]},
     ("好", "确认", [{"op": "add"}])),
    ("  直接说结论  ", ("直接说结论", "", [])),
    (None, ("", "", [])),
    ({"public_message": {"wrong": True}, "thought": "保留", "blackboard_writes": ["有效字段"]},
     ("", "保留", ["有效字段"])),
    ({"public_message": "保留", "thought": [1], "blackboard_writes": "wrong"}, ("保留", "", [])),
])
def test_reply_fields_are_independent(data, result):
    assert chat._parse_agent_three_state(data) == result
