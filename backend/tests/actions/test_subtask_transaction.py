"""子工单、父工单等待态和日志不能出现半批提交。"""
import json
import sqlite3
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from actions.chat import dispatch_subtask as actions
from database import Database
from events import event_manager


@pytest_asyncio.fixture
async def dispatch(monkeypatch):
    db = Database(":memory:")
    await db.connect()
    publish = AsyncMock()
    monkeypatch.setattr(actions, "db", db)
    monkeypatch.setattr(event_manager, "publish_to_project", publish)
    try:
        await db.init_tables()
        dates = {"created_at": "2026-11-27", "updated_at": "2026-11-27"}
        await db.insert("projects", dict(id="p", name="样本", **dates))
        await db.insert("requirements", dict(id="r", project_id="p", title="需求", description="", **dates))
        await db.insert("tickets", dict(id="t", project_id="p", requirement_id="r", title="父工单", status="pending", **dates))
        yield db, publish
    finally:
        await db.disconnect()


SCOPE = {"ticket_id": "t", "project_id": "p"}


@pytest.mark.asyncio
async def test_dispatch_one_then_append_parallel_preserves_titles_audit_and_events(dispatch):
    db, publish = dispatch
    one = await actions.DispatchSubtaskAction().run(dict(**SCOPE, title="第一项"))
    many = await actions.DispatchParallelSubtasksAction().run(dict(**SCOPE, subtasks=[
        {"title": "第二项", "priority": 3}, {"title": "  "}, {"title": "第三项", "start_status": "无效"},
    ]))
    assert one.success and many.success and many.data["count"] == 2
    assert await db.fetch_all("SELECT title, status FROM tickets WHERE parent_ticket_id='t' ORDER BY rowid") == [
        {"title": "[子任务] " + title, "status": "pending"} for title in ("第一项", "第二项", "第三项")]
    logs = await db.fetch_all("SELECT action, from_status, detail FROM ticket_logs ORDER BY rowid")
    assert [(l["action"], l["from_status"]) for l in logs] == [
        ("dispatch_subtask", "pending"), ("dispatch_parallel_subtasks", actions.WAITING_SUBTASKS_STATUS)]
    assert json.loads(logs[1]["detail"])["sub_ticket_ids"] == many.data["sub_ticket_ids"]
    assert publish.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_at", ["last_child", "audit"])
async def test_write_failure_leaves_no_child_no_waiting_parent_no_notification(dispatch, fail_at):
    db, publish = dispatch
    if fail_at == "last_child":
        await db.execute("""CREATE TRIGGER interrupted BEFORE INSERT ON tickets
            WHEN NEW.title='[子任务] 第二项' BEGIN SELECT RAISE(ABORT,'interrupted'); END""")
    else:
        await db.execute("CREATE TRIGGER interrupted BEFORE INSERT ON ticket_logs BEGIN SELECT RAISE(ABORT,'interrupted'); END")
    with pytest.raises(sqlite3.IntegrityError, match="interrupted"):
        await actions.DispatchParallelSubtasksAction().run(dict(**SCOPE, subtasks=[{"title": "第一项"}, {"title": "第二项"}]))
    assert await db.fetch_all("SELECT id,status FROM tickets") == [{"id": "t", "status": "pending"}]
    assert not await db.fetch_all("SELECT id FROM ticket_logs")
    publish.assert_not_awaited()


@pytest.mark.asyncio
async def test_cancelled_parent_cannot_be_restored_to_waiting_by_stale_dispatch(dispatch, monkeypatch):
    db, publish = dispatch
    get_parent = actions.ticket_repo.get_for_project

    async def cancelled_after_read(*args, **kwargs):
        snapshot = await get_parent(*args, **kwargs)
        await db.execute("UPDATE tickets SET status='cancelled' WHERE id='t'")
        return snapshot

    monkeypatch.setattr(actions.ticket_repo, "get_for_project", cancelled_after_read)
    result = await actions.DispatchSubtaskAction().run(dict(**SCOPE, title="延迟派发"))
    assert not result.success and "状态已变化" in result.error
    assert await db.fetch_all("SELECT id,status FROM tickets") == [{"id": "t", "status": "cancelled"}]
    publish.assert_not_awaited()
