"""真实 SQLite 与替代派单器：读写按项目隔离，轮询和手动申请不能重复派工。"""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import HTTPException

from api import bugs
from database import Database
from orchestration import bug_flow
import orchestrator as host

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def store(monkeypatch):
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        for p in ("p","q"):
            await db.insert("projects", {"id":p,"name":p,"created_at":"2026-11-27","updated_at":"2026-11-27"})
        monkeypatch.setattr(bugs, "db", db)
        yield db
    finally:
        await db.disconnect()


async def test_created_and_updated_bug_visible_before_notification(store, monkeypatch):
    seen = []
    async def observe(pid, event, payload):
        row = await bugs.get_bug(pid, payload["bug"]["id"])
        seen.append((pid, event, row["status"]))
    monkeypatch.setattr(bugs.event_manager, "publish_to_project", observe)
    bug = await bugs.create_bug("p", bugs.BugCreate(title="layout", description="alignment"))
    key = bug["id"]
    assert (await bugs.list_bugs("q"))["total"] == 0
    with pytest.raises(HTTPException) as err:
        await bugs.delete_bug("q", key)
    assert err.value.status_code == 404
    fixed = await bugs.update_bug("p", key, bugs.BugUpdate(status="fixed", fix_notes="done"))
    assert fixed["fixed_at"] and fixed["fix_notes"] == "done"
    assert seen == [("p","bug_created","open"), ("p","bug_updated","fixed")]
    assert (await bugs.list_bugs("p","open"))["total"] == 0
    await bugs.delete_bug("p", key)
    assert (await bugs.list_bugs("p"))["total"] == 0


async def test_poll_claim_wins_over_late_manual_start(store, monkeypatch):
    await store.insert("bugs", {"id":"b", "project_id":"p", "title":"x", "description":"sample",
                                "created_at":"2026-11-27", "updated_at":"2026-11-27"})
    worker = SimpleNamespace(run_bug_fix=AsyncMock(), _processing=set())
    monkeypatch.setattr(host, "orchestrator", worker)
    read = bugs._get_bug_or_404
    async def poll_between_read_and_claim(pid, key):
        snapshot = await read(pid, key)
        await bug_flow.poll_open_bugs(worker, store)
        return snapshot
    monkeypatch.setattr(bugs, "_get_bug_or_404", poll_between_read_and_claim)
    with pytest.raises(HTTPException) as err:
        await bugs.start_bug_fix("p", "b")
    assert err.value.status_code == 409
    await asyncio.sleep(0)
    worker.run_bug_fix.assert_awaited_once_with("p","b")
