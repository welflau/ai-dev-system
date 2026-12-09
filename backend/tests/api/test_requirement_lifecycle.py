"""需求的永久删除和批量状态变更只能作用于当前项目、本次需求。"""
import sqlite3
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import BackgroundTasks, HTTPException

from api import requirements as api
from database import Database
from actions.chat import close_requirement as close_action

pytestmark = pytest.mark.asyncio
DATE = "2026-11-27"


@pytest_asyncio.fixture
async def store(monkeypatch):
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        monkeypatch.setattr(api, "db", db)
        monkeypatch.setattr(close_action, "db", db)
        for pid in ("p", "q"):
            await db.insert("projects", {"id": pid, "name": pid, "created_at": DATE, "updated_at": DATE})
        for rid, pid in (("r", "p"), ("keep", "p"), ("other", "q")):
            await db.insert("requirements", {"id": rid, "project_id": pid, "title": rid, "description": rid,
                                             "created_at": DATE, "updated_at": DATE})
            await db.insert("tickets", {"id": rid, "project_id": pid, "requirement_id": rid, "title": rid,
                                        "status": "development_done", "created_at": DATE, "updated_at": DATE})
            await db.insert("chat_messages", {"id": rid, "project_id": pid, "role": "user", "content": rid, "created_at": DATE})
        yield db
    finally:
        await db.disconnect()


async def test_permanent_delete_preserves_shared_project_chat(store):
    with pytest.raises(HTTPException) as err:
        await api.delete_requirement("q", "r")
    assert err.value.status_code == 404
    await api.delete_requirement("p", "r")
    assert {r["id"] for r in await store.fetch_all("SELECT id FROM tickets")} == {"keep", "other"}
    assert {r["id"] for r in await store.fetch_all("SELECT id FROM chat_messages")} == {"r", "keep", "other"}


async def test_permanent_delete_handles_linked_records_and_keeps_independent_bug(store):
    await store.insert("subtasks", {"id": "s", "ticket_id": "r", "title": "sub", "created_at": DATE, "updated_at": DATE})
    await store.insert("ticket_logs", {"id": "l", "project_id": "p", "ticket_id": "r", "subtask_id": "s",
                                      "action": "work", "created_at": DATE})
    await store.insert("ticket_phase_status", {"ticket_id": "r", "phase": "dev"})
    await store.insert("ticket_spec_versions", {"id": "v", "ticket_id": "r", "created_at": DATE})
    await store.insert("bugs", {"id": "b", "project_id": "p", "requirement_id": "r", "title": "bug",
                               "description": "", "created_at": DATE, "updated_at": DATE})
    await store.update("tickets", {"parent_ticket_id": "r"}, "id='keep'")
    await api.delete_requirement("p", "r")
    for table in ("ticket_logs", "subtasks", "ticket_phase_status", "ticket_spec_versions"):
        assert await store.fetch_all(f"SELECT * FROM {table}") == []
    assert (await store.fetch_one("SELECT requirement_id FROM bugs WHERE id='b'")) == {"requirement_id": None}
    assert (await store.fetch_one("SELECT parent_ticket_id FROM tickets WHERE id='keep'")) == {"parent_ticket_id": None}


async def test_late_delete_failure_restores_associations(store):
    await store.insert("subtasks", {"id": "s", "ticket_id": "r", "title": "sub", "created_at": DATE, "updated_at": DATE})
    await store.execute("CREATE TRIGGER reject_removal BEFORE DELETE ON requirements "
                        "BEGIN SELECT RAISE(ABORT, 'archive busy'); END")
    with pytest.raises(sqlite3.IntegrityError, match="archive busy"):
        await api.delete_requirement("p", "r")
    assert await store.fetch_one("SELECT id FROM subtasks WHERE id='s'") == {"id": "s"}
    assert await store.fetch_one("SELECT id FROM tickets WHERE id='r'") == {"id": "r"}


@pytest.mark.parametrize("mode", ["close", "rerun"])
async def test_requirement_and_children_do_not_change_when_audit_fails(store, monkeypatch, mode):
    publish = AsyncMock()
    monkeypatch.setattr(api.event_manager, "publish_to_project", publish)
    await store.update("tickets", {"active_run_id": "current"}, "id='r'")
    await store.execute("CREATE TRIGGER reject_audit BEFORE INSERT ON ticket_logs "
                        "BEGIN SELECT RAISE(ABORT, 'audit unavailable'); END")
    with pytest.raises(sqlite3.IntegrityError, match="audit unavailable"):
        if mode == "rerun":
            await api.rerun_requirement("p", "r", BackgroundTasks())
        else:
            await close_action.CloseRequirementAction.execute_close("p", "r", "sample")
    assert await store.fetch_one("SELECT status,active_run_id FROM tickets WHERE id='r'") == {
        "status": "development_done", "active_run_id": "current"}
    assert (await store.fetch_one("SELECT status FROM requirements WHERE id='r'"))["status"] not in ("cancelled", "decomposed")
    publish.assert_not_awaited()


async def test_close_confirmation_is_rechecked_and_only_published_once(store, monkeypatch):
    publish = AsyncMock()
    monkeypatch.setattr(api.event_manager, "publish_to_project", publish)
    await store.update("tickets", {"active_run_id": "old"}, "id='r'")
    await store.insert("tickets", {"id": "deployed", "project_id": "p", "requirement_id": "r", "title": "delivered",
                                   "status": "deployed", "created_at": DATE, "updated_at": DATE})
    action = close_action.CloseRequirementAction()
    card = await action.run({"project_id": "p", "requirement_id": "r", "reason": "sample"})
    assert card.success and card.data["type"] == "confirm_close_requirement" and card.data["pending_tickets"] == 1
    assert (await store.fetch_one("SELECT status FROM tickets WHERE id='r'"))["status"] == "development_done"
    closed = await action.execute_close("p", "r", "sample")
    again = await action.execute_close("p", "r", "again")
    assert closed.success and closed.data["cancelled_tickets"] == 1 and not again.success
    assert (await store.fetch_one("SELECT status, active_run_id FROM tickets WHERE id='r'")) == {
        "status": "cancelled", "active_run_id": None}
    assert (await store.fetch_one("SELECT status FROM tickets WHERE id='deployed'"))["status"] == "deployed"
    assert (await store.fetch_one("SELECT count(*) AS n FROM ticket_logs"))["n"] == 1
    assert [c.args[1] for c in publish.await_args_list] == ["requirement_status_changed"]


async def test_rerun_clears_previous_delivery_and_emits_only_after_commit(store, monkeypatch):
    observed = []
    async def publish(pid, name, payload):
        row = await store.fetch_one("SELECT status, completed_at, active_run_id FROM tickets WHERE id='r'")
        observed.append((name, row))
    monkeypatch.setattr(api.event_manager, "publish_to_project", publish)
    await store.update("tickets", {"completed_at": DATE, "active_run_id": "old", "assigned_agent": "sample"}, "id='r'")
    result = await api.rerun_requirement("p", "r", BackgroundTasks())
    assert result["tickets_reset"] == 1
    assert observed == [(name, {"status": "pending", "completed_at": None, "active_run_id": None})
                        for name in ("log_added", "requirement_status_changed")]
    assert (await store.fetch_one("SELECT status FROM tickets WHERE id='keep'"))["status"] == "development_done"
