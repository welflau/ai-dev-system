"""用合成数据库与内存任务验证聊天面板的只读查询。"""
from pathlib import Path
from unittest.mock import AsyncMock

import aiosqlite
import httpx
import pytest
import pytest_asyncio

import main
from api import chat
from database import db

PROJECT = "/api/projects/alpha/chat/cli-tasks"
GLOBAL = "/api/chat/cli-tasks"
SEED = Path(__file__).with_name("fixtures") / "chat_cli_task_reads.sql"
pytestmark = pytest.mark.asyncio


def live(tid, owner, session, ts="10:04"):
    return {"id": tid, "type": "cli_task", "title": "内存 " + tid, "tool": "sample", "status": "running",
            "output_lines": ["实时进度"], "created_at": ts, "duration_ms": 9,
            "project_id": owner, "session_key": session, "session_label": "实时"}


@pytest_asyncio.fixture
async def sample(monkeypatch):
    async with aiosqlite.connect(":memory:") as conn:
        conn.row_factory = aiosqlite.Row
        await conn.executescript(SEED.read_text(encoding="utf8"))
        monkeypatch.setattr(db, "_db", conn)
        for tid in list(chat._CLI_TASKS):
            monkeypatch.delitem(chat._CLI_TASKS, tid)
        for task in (live("draft", "alpha", "scene"), live("queued", "alpha", "scene"),
                     live("reminder", "", "scene"), live("beta-note", "beta", "notes")):
            monkeypatch.setitem(chat._CLI_TASKS, task["id"], task)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as c:
            yield c, conn


@pytest.mark.parametrize("base,session,expected", [
    (PROJECT, "", ["queued", "draft", "notes"]), (PROJECT, "scene", ["queued", "draft"]),
    (PROJECT, "notes", ["notes"]), (GLOBAL, "", ["reminder", "memo"]),
    (GLOBAL, "absent", []),
])
async def test_panel_list(sample, base, session, expected):
    c, conn = sample
    await conn.execute("PRAGMA query_only=ON")
    r = await c.get(base, params={"session_id": session})
    assert r.status_code == 200
    tasks = r.json()["tasks"]
    assert [t["id"] for t in tasks] == expected
    by_id = {t["id"]: t for t in tasks}
    if "draft" in by_id:
        assert by_id["draft"] == {"id": "draft", "type": "cli_task", "project_id": "alpha", "title": "项目草稿",
                                  "tool": "sample", "status": "running", "output_lines": ["实时进度"],
                                  "duration_ms": 9, "created_at": "10:02", "session_key": "scene", "session_label": "分镜"}
    if "notes" in by_id:
        assert by_id["notes"]["status"] == "success" and by_id["notes"]["output_lines"] == ["一行", "二行"]


@pytest.mark.parametrize("base,tid", [(PROJECT, "queued"), (GLOBAL, "reminder")])
async def test_live_detail_needs_no_database(sample, monkeypatch, base, tid):
    c, _ = sample
    read = AsyncMock(side_effect=RuntimeError("offline"))
    monkeypatch.setattr(db, "fetch_one", read)
    r = await c.get(base + "/" + tid)
    assert r.status_code == 200 and r.json() == chat._CLI_TASKS[tid]
    read.assert_not_awaited()


@pytest.mark.parametrize("base,tid,title,status,lines,duration,ts", [
    (PROJECT, "notes", "项目笔记", "running", ["一行", "二行"], 12, "10:01"),
    (GLOBAL, "memo", "全局备忘", "success", ["已归档"], 4, "10:03"),
])
async def test_stored_detail_preserves_recorded_status(sample, base, tid, title, status, lines, duration, ts):
    c, _ = sample
    r = await c.get(base + "/" + tid)
    assert r.status_code == 200 and r.json() == {
        "id": tid, "type": "cli_task", "title": title, "tool": "sample", "status": status,
        "created_at": ts, "duration_ms": duration, "output_lines": lines,
    }
    missing = await c.get(base + "/absent")
    assert missing.status_code == 404 and missing.json() == {"detail": "任务不存在"}


@pytest.mark.parametrize("base,owner", [(PROJECT, "alpha"), (GLOBAL, "")])
async def test_db_window_and_memory_fallback(sample, monkeypatch, base, owner):
    c, conn = sample
    for i in range(105):
        tid = f"sample-{i:03}"
        await conn.execute("INSERT INTO cli_task_log(id,project_id,created_at,status,session_key) VALUES(?,?,?,?,?)",
                           (tid, owner, tid, "success", "window"))
    r = await c.get(base, params={"session_id": "window"})
    assert r.status_code == 200
    assert [t["id"] for t in r.json()["tasks"]] == [f"sample-{i:03}" for i in range(104, 4, -1)]
    for i in range(55):
        tid = f"live-{i:03}"
        monkeypatch.setitem(chat._CLI_TASKS, tid, live(tid, owner, "window", tid))
    monkeypatch.setattr(db, "fetch_all", AsyncMock(side_effect=RuntimeError("offline")))
    fallback = await c.get(base, params={"session_id": "window"})
    assert fallback.status_code == 200
    assert [t["id"] for t in fallback.json()["tasks"]] == [f"live-{i:03}" for i in range(54, 4, -1)]


@pytest.mark.parametrize("owner,session", [("beta", "scene"), ("alpha", "different")])
async def test_overlay_requires_matching_scope(sample, monkeypatch, owner, session):
    from services.chat.cli_task_reads import read_task_list

    monkeypatch.setitem(chat._CLI_TASKS, "draft", live("draft", owner, session))
    items = await read_task_list("alpha", "scene")
    draft, = [t for t in items if t["id"] == "draft"]
    assert (draft["output_lines"], draft["duration_ms"], draft["status"]) == (["历史进度"], 7, "success")


@pytest.mark.parametrize("owner,tid,other,title", [("alpha", "notes", "", "项目笔记"), ("", "memo", "alpha", "全局备忘")])
async def test_detail_uses_scoped_database_after_ineligible_cache(sample, monkeypatch, owner, tid, other, title):
    from services.chat.cli_task_reads import read_task_detail

    monkeypatch.setitem(chat._CLI_TASKS, tid, live(tid, other, "scene"))
    record = await read_task_detail(owner, tid)
    assert record["title"] == title
    assert await read_task_detail("unassigned-project", tid) is None


async def test_database_error_without_live_detail_is_still_not_found(sample, monkeypatch):
    c, _ = sample
    monkeypatch.setattr(db, "fetch_one", AsyncMock(side_effect=RuntimeError("offline")))
    r = await c.get(GLOBAL + "/memo")
    assert r.status_code == 404 and r.json() == {"detail": "任务不存在"}
