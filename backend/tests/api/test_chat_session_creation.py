"""通过完整 HTTP 路由创建会话；数据库使用生产建表和写入逻辑，数据只存内存。"""
import asyncio
from datetime import datetime

import httpx
import pytest
import pytest_asyncio

import main
from database import db

PROJECT = "/api/projects/alpha/chat/sessions"
GLOBAL = "/api/chat/sessions"
pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def client(monkeypatch):
    monkeypatch.setattr(db, "db_path", ":memory:")
    monkeypatch.setattr(db, "_db", None)
    monkeypatch.setattr(db, "_write_lock", asyncio.Lock())
    await db.connect()
    try:
        await db.init_tables()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as c:
            yield c
    finally:
        await db.disconnect()


@pytest.mark.parametrize("url,owner", [(PROJECT, "alpha"), (GLOBAL, None)])
@pytest.mark.parametrize("payload,title,source", [
    ({}, "新对话", "chat"),
    ({"title": None, "source": None}, "新对话", "chat"),
    ({"title": "", "source": ""}, "新对话", "chat"),
    ({"title": "分镜讨论", "source": "group"}, "分镜讨论", "group"),
    ({"title": " 草案 ", "source": "custom"}, " 草案 ", "custom"),
])
async def test_creation_persists_the_returned_session(client, url, owner, payload, title, source):
    response = await client.post(url, json=payload)
    assert response.status_code == 200
    result = response.json()
    assert set(result) == {"id", "title", "created_at"}
    assert result["id"].startswith("sess-") and result["title"] == title
    datetime.fromisoformat(result["created_at"])
    row = await db.fetch_one("SELECT id, title, source, project_id, created_at, updated_at FROM chat_sessions "
                             "WHERE id = ?", (result["id"],))
    assert row == {**result, "source": source, "project_id": owner, "updated_at": result["created_at"]}


async def test_new_sessions_appear_only_in_their_own_list(client):
    ids = []
    for url in (PROJECT, GLOBAL):
        created = await client.post(url, json={})
        assert created.status_code == 200
        ids.append(created.json()["id"])
    assert ids[0] != ids[1]
    for url, expected in [(PROJECT, [(ids[0], 0)]), (GLOBAL, [(ids[1], 0)]),
                          ("/api/projects/beta/chat/sessions", [])]:
        listed = await client.get(url)
        assert listed.status_code == 200
        assert [(s["id"], s["message_count"]) for s in listed.json()["sessions"] if s["id"] in ids] == expected


@pytest.mark.parametrize("url", [PROJECT, GLOBAL])
@pytest.mark.parametrize("kwargs", [{}, {"json": {"title": []}}, {"json": {"source": {}}}])
async def test_invalid_body_does_not_create_a_session(client, url, kwargs):
    before = await db.fetch_all("SELECT * FROM chat_sessions ORDER BY id")
    assert (await client.post(url, **kwargs)).status_code == 422
    assert await db.fetch_all("SELECT * FROM chat_sessions ORDER BY id") == before
