"""检查项目/全局对话的 SQLite 记录和发布到页面的事件。"""
import json
from unittest.mock import AsyncMock

import pytest

import llm_client as lc
from events import event_manager
from session_logger import session_logger

pytestmark = pytest.mark.asyncio


@pytest.fixture
def recorder(monkeypatch):
    lc.clear_llm_context()
    for obj, name in [(session_logger, "log_llm"), (event_manager, "publish_to_project"), (event_manager, "publish")]:
        monkeypatch.setattr(obj, name, AsyncMock())
    try:
        yield
    finally:
        lc.clear_llm_context()


@pytest.mark.parametrize("project", [True, False])
async def test_conversation_and_feed_use_same_scope(patched_db, seed_data, recorder, project):
    lc.set_llm_context(project_id="proj-001" if project else None, ticket_id="tk-parent" if project else None,
                       agent_type="Writer", action="review", turn_id="turn-3")
    client = lc.LLMClient({"api_format": "cli", "cli_type": "custom", "model": "base", "cli_model": "actual"})
    messages = [{"role": "user", "content": "对白"}]
    await client._save_conversation(messages, "答复", {"input_tokens": 5, "output_tokens": 3, "cost_usd": 0.7}, 125)
    row = await patched_db.fetch_one("SELECT * FROM llm_conversations WHERE turn_id=?", ("turn-3",))
    assert (row["model"], row["cost_usd"], row["duration_ms"], row["response"]) == ("actual", 0.7, 125, "答复")
    assert json.loads(row["messages"]) == messages
    assert row["started_at"] < row["created_at"]
    logs = await patched_db.fetch_all("SELECT * FROM ticket_logs WHERE action='llm_call'")
    if project:
        channel, name, payload = event_manager.publish_to_project.await_args.args
        assert len(logs) == 1 and (logs[0]["id"], logs[0]["detail"]) == (payload["id"], payload["detail"])
        assert channel == payload["project_id"] == row["project_id"] == "proj-001"
    else:
        channel, name, payload = event_manager.publish.await_args.args
        assert channel == "global" and not logs and row["project_id"] is None and "project_id" not in payload
    assert name == "log_added" and json.loads(payload["detail"])["model"] == "actual"
    session_logger.log_llm.assert_awaited_once()


async def test_tool_summary_keeps_early_calls_but_saves_last_four_messages(patched_db, recorder):
    client = lc.LLMClient({"model": "claude-sonnet-4"})
    messages = [
        {"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": "read_local_file",
                                         "input": {"path": "scene.txt"}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": "summary"}]},
        {"role": "assistant", "content": "draft"}, {"role": "user", "content": "revise"},
        {"role": "assistant", "content": [{"type": "text", "text": "final"}]},
    ]
    await client._save_tools_conversation(messages, 10, 2, 10)
    row = await patched_db.fetch_one("SELECT * FROM llm_conversations")
    assert json.loads(row["messages"]) == messages[-4:] and row["response"] == "final"
    tool, = json.loads(row["tools_json"])
    assert (tool["tool"], tool["args_hint"], tool["summary"]) == ("read_local_file", "scene.txt", "summary")
    assert (row["input_tokens"], row["output_tokens"]) == (10, 2)
