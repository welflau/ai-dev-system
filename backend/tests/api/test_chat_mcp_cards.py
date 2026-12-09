"""聊天回调通过 HTTP 生成卡片；只在用户确认后才变更需求。"""
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio

import main
from api import chat
from database import Database, db
from events import event_manager

pytestmark = pytest.mark.asyncio
BASE = "/api/projects/p/chat/mcp-action"


@pytest_asyncio.fixture
async def card_api(monkeypatch):
    store = Database(":memory:")
    await store.connect()
    try:
        await store.init_tables()
        monkeypatch.setattr(db, "_db", store._db)
        publish = AsyncMock()
        monkeypatch.setattr(event_manager, "publish_to_project", publish)
        for pid in ("p", "other"):
            await store.insert("projects", dict(id=pid, name=pid, created_at="1", updated_at="1"))
            await store.insert("requirements", dict(id=pid, project_id=pid, title="草案", description="",
                                                   status="in_progress", created_at="1", updated_at="1"))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://local") as client:
            yield client, store, publish
    finally:
        await store.disconnect()


async def test_close_callback_uses_project_from_url_and_only_offers_a_card(card_api):
    client, store, publish = card_api
    for rid in ("p", "other"):
        await store.insert("tickets", dict(id=rid, project_id=rid, requirement_id=rid, title="T",
                                          status="pending", created_at="1", updated_at="1"))
    response = await client.post(BASE, json={"action": "close_requirement",
                                 "data": {"requirement_id": "草案", "project_id": "other"}})
    assert response.status_code == 200
    result = response.json()
    card = result["action"]
    assert (card["type"], card["requirement_id"], card["pending_tickets"]) == ("confirm_close_requirement", "p", 1)
    assert card["_message_id"] == result["msg_id"]
    assert [call.args[1] for call in publish.await_args_list] == ["chat_mcp_action", "chat_mcp_action_id"]
    assert await store.fetch_all("SELECT DISTINCT status FROM requirements") == [{"status": "in_progress"}]
    assert await store.fetch_all("SELECT DISTINCT status FROM tickets") == [{"status": "pending"}]
    assert not await store.fetch_all("SELECT id FROM ticket_logs")


async def test_saved_bug_card_names_the_bug_after_reload(card_api):
    client, store, _ = card_api
    r = (await client.post(BASE, json={"action": "confirm_bug", "data": {"title": "闪退", "priority": "bad"}})).json()
    row = await store.fetch_one("SELECT content,action_state FROM chat_messages WHERE id=?", (r["msg_id"],))
    assert r["action"]["priority"] == "high"
    assert row == {"content": "缺陷草稿「闪退」已生成，请在下方确认：", "action_state": "pending"}


async def test_persistence_failure_still_sends_card_without_id(card_api, monkeypatch):
    client, _, publish = card_api
    monkeypatch.setattr(chat, "_save_chat_message", AsyncMock(side_effect=RuntimeError("存储不可用")))
    body = (await client.post(BASE, json={"action": "confirm_direct_ticket", "data": {"title": "A"}})).json()
    assert body["status"] == "ok" and body["msg_id"] is None and "_message_id" not in body["action"]
    publish.assert_awaited_once_with("p", "chat_mcp_action", {"msg_id": None, "action": body["action"]})


async def test_rejections_do_not_store_or_publish_cards(card_api):
    client, store, publish = card_api
    await store.update("projects", {"traits": "category:video，pipeline:video"}, "id='p'")
    payload = {"action": "confirm_requirement", "data": {"title": "Next.js 首页"}}
    assert (await client.post(BASE.replace("/p/", "/absent/"), json=payload)).status_code == 404
    rejected = (await client.post(BASE, json=payload)).json()
    assert rejected["status"] == "error" and "不能创建网页" in rejected["message"]
    for name in ("confirm_requirement", "confirm_bug", "confirm_direct_ticket"):
        assert (await client.post(BASE, json={"action": name, "data": {}})).status_code == 400
    assert (await client.post(BASE, json={"action": "execute_close", "data": {}})).json()["status"] == "no_action"
    await store.update("requirements", {"status": "completed"}, "id='p'")
    rejected = (await client.post(BASE, json={"action": "close_requirement", "data": {"requirement_id": "p"}})).json()
    assert rejected == {"status": "error", "message": "需求已处于终态「已完成」，无需操作"}
    publish.assert_not_awaited()
    assert not await store.fetch_all("SELECT id FROM chat_messages")
