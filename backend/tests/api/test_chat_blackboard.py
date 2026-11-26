"""用真实内存 SQLite 验证刷新、快照版本及旧库升级；不启动模型。"""
import json
import sqlite3
import sys
from contextlib import aclosing
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio

from api import chat
from database import Database, SCHEMA_SQL, db
from fastapi import FastAPI

pytestmark = pytest.mark.asyncio
URL = "/api/projects/studio/chat/group/board"


@pytest_asyncio.fixture
async def memory(monkeypatch):
    store = Database(":memory:")
    await store.connect()
    try:
        monkeypatch.setattr(db, "_db", store._db)
        monkeypatch.setattr(db, "_write_lock", store._write_lock)
        await store._db.executescript(SCHEMA_SQL)
        yield store
    finally:
        await store.disconnect()


async def refresh(session):
    app = FastAPI()
    app.include_router(chat.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        return await client.get(URL, params={"session_id": session})


async def test_refresh_and_update(memory):
    board = chat._empty_board("review", "studio", "分镜")
    assert board["version"] == 0 and board["decisions"] == []
    await chat._save_blackboard(board)
    assert board["version"] == 1
    board["decisions"].append({"agent": "Dev", "content": "先画草图"})
    await chat._save_blackboard(board)
    result = await refresh("review")
    assert result.status_code == 200 and result.json() == {"board": board}
    rows = await memory.fetch_all("SELECT version, state_json, updated_at FROM chat_blackboards")
    assert len(rows) == 1 and rows[0]["version"] == board["version"] == 2
    assert rows[0]["updated_at"] and json.loads(rows[0]["state_json"]) == board


@pytest.mark.parametrize("state", [None, "{broken"])
async def test_no_snapshot(memory, state):
    if state is not None:
        await memory.execute("INSERT INTO chat_blackboards VALUES (?,?,?,?,?)", ("review", "studio", state, 1, "now"))
    result = await refresh("review")
    assert result.status_code == 200 and result.json() == {"board": None}


async def test_requires_session(memory):
    app = FastAPI()
    app.include_router(chat.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get(URL)).status_code == 422


@pytest.mark.parametrize("failure", ["sqlite", "encoding"])
async def test_failed_save_retry_advances_once(memory, failure):
    board = chat._empty_board("review", "studio", "分镜")
    await chat._save_blackboard(board)
    if failure == "sqlite":
        await memory.execute("CREATE TRIGGER reject_write BEFORE UPDATE ON chat_blackboards "
                             "BEGIN SELECT RAISE(ABORT, 'test write failure'); END")
        error = sqlite3.IntegrityError
    else:
        board["extra"] = object()
        error = TypeError
    with pytest.raises(error):
        await chat._save_blackboard(board)
    assert board["version"] == 1
    assert (await refresh("review")).json()["board"]["version"] == 1
    board.pop("extra", None)
    if failure == "sqlite":
        await memory.execute("DROP TRIGGER reject_write")
    await chat._save_blackboard(board)
    assert board["version"] == 2 and (await refresh("review")).json() == {"board": board}


async def test_two_projects_can_keep_their_default_board(memory):
    from services.chat.blackboard import load_blackboard
    for project, topic in (("studio", "分镜"), ("audio", "对白")):
        await chat._save_blackboard(chat._empty_board("default", project, topic))
    assert (await load_blackboard("studio", "default"))["topic"] == "分镜"
    assert (await load_blackboard("audio", "default"))["topic"] == "对白"


@pytest.mark.parametrize("state", ['[]', '{"project_id":"old","session_id":"review"}',
                                   '{"project_id":"studio","session_id":"retired"}'])
async def test_unusable_legacy_state(memory, state):
    from services.chat.blackboard import load_blackboard
    await memory.execute("INSERT INTO chat_blackboards VALUES (?,?,?,?,?)", ("review", "studio", state, 1, "now"))
    assert await load_blackboard("studio", "review") is None


@pytest.mark.parametrize("generate", [chat._group_board_generator, chat._group_board_pm_generator])
async def test_stream_starts_from_saved_snapshot(memory, monkeypatch, generate):
    # 只取 board_init：不发模型请求，也不保存消息。
    monkeypatch.setitem(sys.modules, "llm_client", SimpleNamespace(
        llm_client=None, set_llm_context=None, clear_llm_context=None))
    board = chat._empty_board("default", "studio", "分镜")
    board["facts"] = [{"content": "有三幅草图"}]
    await chat._save_blackboard(board)
    req = chat.GroupBoardRequest(message="继续分镜")
    async with aclosing(generate("studio", {}, req)) as stream:
        assert (await anext(stream)).startswith(b"event: turn_begin")
        event = (await anext(stream)).decode()
    assert event.startswith("event: board_init")
    restored = json.loads(event.split("data: ", 1)[1])["board"]
    assert (restored["version"], restored["project_id"], restored["facts"]) == (1, "studio", board["facts"])


async def make_legacy(store):
    await store._db.executescript("""
        DROP TABLE chat_blackboards;
        CREATE TABLE chat_blackboards(session_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, state_json TEXT NOT NULL,
                                      version INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL);
        CREATE INDEX idx_chat_blackboards_project ON chat_blackboards(project_id);
    """)
    state = '{"topic": "分镜", "project_id": "studio", "session_id": "review", "version": 7}'
    await store.execute("INSERT INTO chat_blackboards VALUES(?,?,?,?,?)", ("review", "studio", state, 7, "then"))
    await store.execute("INSERT INTO chat_blackboards VALUES(?,?,?,?,?)", ("old", "studio", "{broken", 3, "then"))
    return await store.fetch_all("SELECT * FROM chat_blackboards ORDER BY session_id")


async def test_old_db_upgrades_once_and_can_continue(memory):
    rows = await make_legacy(memory)
    for _ in range(2):
        await memory.init_tables()
        assert await memory.fetch_all("SELECT * FROM chat_blackboards ORDER BY session_id") == rows
    board = (await refresh("review")).json()["board"]
    assert board["version"] == 7
    await chat._save_blackboard(board)
    assert board["version"] == 8
    await chat._save_blackboard(chat._empty_board("review", "audio", "对白"))
    assert (await refresh("review")).json()["board"] == board


async def test_failed_migration_rolls_back(memory, monkeypatch):
    rows = await make_legacy(memory)
    execute = memory._db.execute

    def fail_copy(sql, *args):
        if sql.lstrip().startswith("INSERT INTO chat_blackboards("):
            raise sqlite3.OperationalError("interrupted copy")
        return execute(sql, *args)

    with monkeypatch.context() as patch:
        patch.setattr(memory._db, "execute", fail_copy)
        with pytest.raises(sqlite3.OperationalError, match="interrupted copy"):
            await memory._migrate_blackboard_key()
    assert await memory.fetch_all("SELECT * FROM chat_blackboards ORDER BY session_id") == rows
    key = [r["name"] for r in await memory.fetch_all("PRAGMA table_info(chat_blackboards)") if r["pk"]]
    assert key == ["session_id"]
    await memory.init_tables()
    assert (await refresh("review")).json()["board"]["version"] == 7
