"""多个读者短暂重叠（例如浏览器重连）时，生产者和现有读者保持同一频道。"""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from api import chat


async def reader(session):
    request = SimpleNamespace(is_disconnected=AsyncMock(return_value=False))
    return (await chat.global_chat_thinking_stream(session, request)).body_iterator


@pytest.mark.asyncio
async def test_disconnect_keeps_other_reader_connected_to_producer():
    sid = "thinking-overlap"
    first, second = await reader(sid), await reader(sid)
    producer = chat.get_thinking_queue(sid)
    try:
        for it in (first, second):
            producer.put_nowait({"step": 1})
            assert (await anext(it))["event"] == "chat_thinking_log"
        await first.aclose()
        assert chat.get_thinking_queue(sid) is producer
        producer.put_nowait({"step": 2})
        assert (await anext(second))["data"] == '{"step": 2}'
    finally:
        await first.aclose()
        await second.aclose()
    assert sid not in chat._THINKING_QUEUES


@pytest.mark.asyncio
async def test_end_reaches_all_readers_and_old_cleanup_preserves_replacement():
    sid = "thinking-end"
    first, second = await reader(sid), await reader(sid)
    producer = chat.get_thinking_queue(sid)
    for it in (first, second):
        producer.put_nowait({"step": 1})
        await anext(it)
    producer.put_nowait(None)
    with pytest.raises(StopAsyncIteration):
        await anext(first)
    chat.remove_thinking_queue(sid)
    replacement = chat.get_thinking_queue(sid)
    try:
        with pytest.raises(StopAsyncIteration):
            await anext(second)
        assert replacement is not producer and chat.get_thinking_queue(sid) is replacement
        assert replacement.empty()
    finally:
        await second.aclose()
        chat.remove_thinking_queue(sid)
