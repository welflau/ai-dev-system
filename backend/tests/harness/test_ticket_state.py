"""父工单恢复的事务边界：冲突不改写，审计失败则回滚，通知只能看到提交后的结果。"""
import asyncio
import json
import sqlite3
from unittest.mock import AsyncMock

import pytest

from repositories import ticket_state

pytestmark = pytest.mark.asyncio


def move(db, **overrides):
    args = dict(project_id="proj-001", ticket_id="tk-parent", expected="development_in_progress",
                target="pending", agent="Orchestrator", action="subtasks_complete",
                detail={"message": "恢复父工单"})
    return ticket_state.transition(db, **(args | overrides))


async def test_racing_writers_notify_only_after_commit(patched_db, seed_data, monkeypatch):
    seen = []

    async def notify(project_id, name, data):
        assert not patched_db._db.in_transaction
        row = await patched_db.fetch_one(
            "SELECT t.status, t.updated_at, l.* FROM tickets t JOIN ticket_logs l ON l.ticket_id=t.id"
        )
        seen.append((project_id, name, data, row))

    monkeypatch.setattr(ticket_state.event_manager, "publish_to_project", notify)
    assert sorted(await asyncio.gather(move(patched_db), move(patched_db))) == [False, True]
    assert len(seen) == 1
    project_id, name, data, row = seen[0]
    assert (project_id, name, data) == (
        "proj-001", "ticket_status_changed",
        {"ticket_id": "tk-parent", "from": "development_in_progress", "to": "pending"},
    )
    assert row["status"] == row["to_status"] == "pending"
    assert row["requirement_id"] == "req-001" and row["updated_at"] == row["created_at"]
    assert (row["agent_type"], row["action"], row["level"]) == ("Orchestrator", "subtasks_complete", "info")
    assert json.loads(row["detail"]) == {"message": "恢复父工单"}
    assert len(await patched_db.fetch_all("SELECT id FROM ticket_logs")) == 1


async def test_audit_failure_rolls_back_state_and_skips_notification(patched_db, seed_data, monkeypatch):
    notify = AsyncMock()
    monkeypatch.setattr(ticket_state.event_manager, "publish_to_project", notify)
    await patched_db.execute("""CREATE TRIGGER refuse_log BEFORE INSERT ON ticket_logs
                                BEGIN SELECT RAISE(ABORT, 'audit unavailable'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="audit unavailable"):
        await move(patched_db)
    row = await patched_db.fetch_one("SELECT status FROM tickets WHERE id='tk-parent'")
    assert row["status"] == "development_in_progress"
    assert not await patched_db.fetch_all("SELECT id FROM ticket_logs")
    notify.assert_not_awaited()


async def test_wrong_project_cannot_transition_and_notification_failure_is_post_commit(patched_db, seed_data, monkeypatch):
    notify = AsyncMock(side_effect=RuntimeError("subscriber offline"))
    monkeypatch.setattr(ticket_state.event_manager, "publish_to_project", notify)
    assert not await move(patched_db, project_id="unrelated")
    notify.assert_not_awaited()
    assert await move(patched_db)
    assert not await move(patched_db)  # 断线后重试不应重复改态、记账或发事件
    notify.assert_awaited_once()
    assert (await patched_db.fetch_one("SELECT status FROM tickets WHERE id='tk-parent'"))["status"] == "pending"
    assert len(await patched_db.fetch_all("SELECT id FROM ticket_logs")) == 1
