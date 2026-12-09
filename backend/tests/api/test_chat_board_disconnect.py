"""会议成员仍在生成回复时，关闭 SSE 必须等待本轮成员退出。"""
import asyncio
from contextlib import aclosing
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from api import chat


@pytest.mark.asyncio
async def test_disconnect_during_member_deltas_closes_every_member(monkeypatch):
    started, stopped, release = set(), set(), asyncio.Event()
    async def member(model, project_id, agent, project, board, question, transcript, queue, turn):
        try:
            started.add(agent)
            await queue.put({"agent": agent, "kind": "content", "delta": "sample"})
            await release.wait()
            return agent, None
        finally:
            stopped.add(agent)
    monkeypatch.setitem(sys.modules, "llm_client", SimpleNamespace(
        llm_client=object(), set_llm_context=lambda **kw: None, clear_llm_context=lambda: None))
    monkeypatch.setattr(chat, "_pm_call_agent_stream", member)
    monkeypatch.setattr(chat, "_load_blackboard", AsyncMock(return_value=chat._empty_board("s", "p", "主题")))
    monkeypatch.setattr(chat, "_save_blackboard", AsyncMock())
    monkeypatch.setattr(chat, "_save_chat_message", AsyncMock())
    monkeypatch.setattr(chat, "_pm_route_topic", AsyncMock(return_value={"topic_relation": "continue"}))
    monkeypatch.setattr(chat, "_pm_decide", AsyncMock(return_value={"action": "ask"}))
    req = chat.GroupBoardRequest(message="讨论", agents=["DevAgent", "TestAgent"])
    try:
        async with aclosing(chat._group_board_pm_generator("p", {}, req)) as gen:
            async for data in gen:
                if data.startswith(b"event: agent_stream"):
                    break
        assert stopped == started == {"DevAgent", "TestAgent"}
        assert chat._save_chat_message.await_count == 1
    finally:
        release.set()
        await asyncio.sleep(0)
