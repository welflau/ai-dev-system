"""发言、会话标题、条数同次提交；旧客户端重复使用 session_id 时仍按项目隔离。"""
import asyncio
import sqlite3
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from api import chat
from database import Database

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def store(monkeypatch):
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        monkeypatch.setattr(chat, "db", db)
        monkeypatch.setattr(chat, "_snapshot_llm_meta", AsyncMock(return_value={
            "api_format": None, "cli_type": None, "llm_model": None}))
        await db.insert("projects", dict(id="p", name="P", created_at="1", updated_at="1"))
        yield db
    finally:
        await db.disconnect()


async def test_count_failure_does_not_leave_an_orphan_message_or_session(store):
    await store.execute("CREATE TRIGGER full_session BEFORE UPDATE OF message_count ON chat_sessions "
                        "BEGIN SELECT RAISE(ABORT, 'cannot count'); END")
    with pytest.raises(sqlite3.IntegrityError, match="cannot count"):
        await chat._save_chat_message("p", "user", "第一条", session_id="new")
    assert not await store.fetch_all("SELECT id FROM chat_messages")
    assert not await store.fetch_all("SELECT id FROM chat_sessions WHERE id='new'")


async def test_project_does_not_rename_global_session_with_same_legacy_id(store):
    await chat._save_chat_message("__global__", "assistant", "欢迎", session_id="default")
    await chat._save_chat_message("p", "user", "项目私有标题", session_id="default")
    assert await store.fetch_one("SELECT title,message_count FROM chat_sessions WHERE id='default'") == {
        "title": "新对话", "message_count": 1}
    assert await store.fetch_one("SELECT content FROM chat_messages WHERE project_id='p' AND session_id='default'") == {
        "content": "项目私有标题"}


async def test_parallel_first_messages_are_all_counted_and_title_set_once(store):
    ids = await asyncio.gather(*(chat._save_chat_message("p", "user", f"用户 {i}", session_id="shared") for i in range(6)))
    row = await store.fetch_one("SELECT title,message_count FROM chat_sessions WHERE id='shared'")
    assert row["message_count"] == len(set(ids)) == 6
    first = await store.fetch_one("SELECT content FROM chat_messages WHERE session_id='shared' ORDER BY rowid LIMIT 1")
    assert row["title"] == first["content"]
