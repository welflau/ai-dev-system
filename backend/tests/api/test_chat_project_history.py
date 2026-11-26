"""项目历史是跨会话的显示窗口；只使用临时 SQLite，不启动生命周期。"""
from pathlib import Path

import aiosqlite
import httpx
import pytest
import pytest_asyncio

import main
from database import db

HISTORY = "/api/projects/{}/chat/history"
SEED = Path(__file__).with_name("fixtures") / "chat_project_history.sql"
pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def sample(monkeypatch):
    async with aiosqlite.connect(":memory:") as conn:
        conn.row_factory = aiosqlite.Row
        await conn.executescript(SEED.read_text(encoding="utf8"))
        monkeypatch.setattr(db, "_db", conn)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app, raise_app_exceptions=False),
                                     base_url="http://test") as client:
            yield client, conn


async def test_take_newest_then_display_in_ascending_order(sample):
    client, conn = sample
    await conn.execute("PRAGMA query_only=ON")
    r = await client.get(HISTORY.format("alpha"), params={"limit": 5})
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 5
    assert [m["id"] for m in body["messages"]] == ["m2", "m3", "m4", "m5", "m6"]
    assert {m["session_id"] for m in body["messages"]} == {"one", "two"}


async def test_old_message_display_and_wire_fields(sample):
    client, conn = sample
    await conn.execute("PRAGMA query_only=ON")
    r = await client.get(HISTORY.format("alpha"))
    assert r.status_code == 200
    rows = r.json()["messages"]
    assert [(m["id"], m["content"]) for m in rows] == [
        ("m0", "起草分镜"), ("m1", "文档「outline.md」已生成。"), ("m2", "文档「分镜表」已生成。"),
        ("m3", "草案已归档。"), ("m4", ""), ("m5", "操作已完成。"), ("m6", "保留这段文字。"),
    ]
    doc, archived = rows[2:4]
    assert (doc["images"], doc["thinking"], doc["action_result"]) == (["board.png"], [{"round": 1}], {"ok": True})
    assert doc["action_state"] == "executed" and isinstance(doc["action_data"], str)
    assert (archived["images"], archived["thinking"], archived["action_result"]) == ([], [], "旧版纯文本")
    assert "images_json" not in doc and "thinking_json" not in doc


async def test_default_window_and_equal_timestamps(sample):
    client, _ = sample
    r = await client.get(HISTORY.format("bulk"))
    assert r.status_code == 200 and r.json()["total"] == 50
    assert [m["id"] for m in r.json()["messages"]] == [f"bulk-{n:02}" for n in range(5, 55)]


@pytest.mark.parametrize("project,limit", [("empty", 50), ("alpha", 0)])
async def test_empty_page(sample, project, limit):
    client, _ = sample
    r = await client.get(HISTORY.format(project), params={"limit": limit})
    assert r.status_code == 200 and r.json() == {"messages": [], "total": 0}


async def test_missing_project_and_invalid_limit(sample):
    client, _ = sample
    missing = await client.get(HISTORY.format("missing"))
    assert missing.status_code == 404 and missing.json()["detail"] == "项目不存在"
    invalid = await client.get(HISTORY.format("alpha"), params={"limit": "many"})
    assert invalid.status_code == 422 and invalid.json()["detail"][0]["loc"] == ["query", "limit"]


@pytest.mark.parametrize("legacy", ["旧记录没有 JSON", "[]"])
async def test_unusable_old_action_keeps_the_history_readable(sample, legacy):
    client, conn = sample
    await conn.execute("UPDATE chat_messages SET action_data=? WHERE id='m5'", (legacy,))
    await conn.execute("PRAGMA query_only=ON")
    r = await client.get(HISTORY.format("alpha"))
    assert r.status_code == 200
    assert r.json()["total"] == 7
    msg = next(m for m in r.json()["messages"] if m["id"] == "m5")
    assert (msg["content"], msg["action_data"]) == ("操作已完成。", legacy)
