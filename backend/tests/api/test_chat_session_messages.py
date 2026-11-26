"""实际 HTTP 路由和异步 SQLite；所有工单、卡片和写入均为内存样本。"""
import json
from pathlib import Path

import aiosqlite
import httpx
import pytest
import pytest_asyncio

import main
from database import db

PROJECT = "/api/projects/alpha/chat/sessions/shared/messages"
GLOBAL = "/api/chat/sessions/shared/messages"
SEED = Path(__file__).with_name("fixtures") / "chat_session_messages.sql"
pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def sample(monkeypatch):
    async with aiosqlite.connect(":memory:") as conn:
        conn.row_factory = aiosqlite.Row
        await conn.executescript(SEED.read_text(encoding="utf8"))
        monkeypatch.setattr(db, "_db", conn)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
            yield client, conn


async def test_project_repairs_only_matching_card_once(sample):
    client, conn = sample
    before = conn.total_changes
    first = await client.get(PROJECT)
    assert first.status_code == 200
    body = first.json()
    assert body["session_id"] == "shared"
    rows = body["messages"]
    assert [m["id"] for m in rows] == ["a-1", "a-2", "a-3", "a-4"]
    result = {"ticket_id": "chosen", "title": "封面", "at": "02"}
    assert rows[1]["action_state"] == "executed" and rows[1]["action_result"] == result
    assert rows[2]["action_state"] == rows[3]["action_state"] == "pending"
    assert rows[2]["action_result"] == "legacy text"
    assert conn.total_changes == before + 1
    stored = await db.fetch_one("SELECT action_state, action_result FROM chat_messages WHERE id='a-2'")
    assert stored["action_state"] == "executed" and json.loads(stored["action_result"]) == result
    again = await client.get(PROJECT)
    assert again.status_code == 200 and again.json() == body and conn.total_changes == before + 1


async def test_global_never_looks_up_tickets_or_repairs(sample):
    client, conn = sample
    statements = []
    await conn.set_trace_callback(statements.append)
    before = conn.total_changes
    r = await client.get(GLOBAL)
    assert r.status_code == 200
    rows = r.json()["messages"]
    assert [m["id"] for m in rows] == ["g-0", "g-1"]
    assert rows[1]["action_state"] == "pending" and rows[1]["action_result"] == "legacy text"
    assert rows[1]["images"] == rows[1]["thinking"] == []
    assert conn.total_changes == before and not any("tickets" in sql.lower() for sql in statements)


@pytest.mark.parametrize("url,first", [(PROJECT, "a-1"), (GLOBAL, "g-0")])
async def test_limit_and_wire_format(sample, url, first):
    client, conn = sample
    before = conn.total_changes
    r = await client.get(url, params={"limit": 1})
    assert r.status_code == 200
    msg, = r.json()["messages"]
    assert (msg["id"], msg["images"], msg["thinking"], msg["action_result"]) == (
        first, ["cover.png"], ["检查"], {"ok": True})
    assert "images_json" not in msg and "thinking_json" not in msg
    assert conn.total_changes == before


@pytest.mark.parametrize("url", [PROJECT, GLOBAL])
async def test_missing_session_and_invalid_limit(sample, url):
    client, _ = sample
    r = await client.get(url.replace("shared", "missing"))
    assert r.status_code == 200 and r.json() == {"messages": [], "session_id": "missing"}
    r = await client.get(url, params={"limit": "many"})
    assert r.status_code == 422 and r.json()["detail"][0]["loc"] == ["query", "limit"]


async def test_unsuccessful_repair_keeps_original_card(sample):
    client, conn = sample
    await conn.execute("PRAGMA query_only=ON")
    r = await client.get(PROJECT)
    assert r.status_code == 200
    card = r.json()["messages"][1]
    assert card["action_state"] == "pending" and card["action_result"] is None
