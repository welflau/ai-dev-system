"""回退请求在耗时 SOP 解析及失败的数据库审计后不能改写另一轮执行。"""
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

import orchestrator as runtime
from database import Database
from orchestration import rewind, ticket_log


@pytest_asyncio.fixture
async def env(monkeypatch):
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        dates = dict(created_at="now",updated_at="now")
        await db.insert("projects",dict(id="p",name="p",**dates))
        await db.insert("requirements",dict(id="r",project_id="p",title="r",description="",**dates))
        await db.insert("tickets",dict(id="t",project_id="p",requirement_id="r",title="t",status="development_done",
                                       active_run_id="first",**dates))
        orch=runtime.TicketOrchestrator.__new__(runtime.TicketOrchestrator)
        orch._pending_restart={}
        orch._processing=set()
        orch._HARD_TERMINAL={"cancelled","blocked","deployed","testing_done","done","completed"}
        orch._publish_ticket_ready=AsyncMock()
        orch._resolve_phase_entry_status=AsyncMock(return_value="architecture_done")
        orch._is_forward_jump=AsyncMock(return_value=False)
        orch.post_milestone_comment=AsyncMock()
        monkeypatch.setattr(runtime,"db",db)
        monkeypatch.setattr(rewind.event_manager,"publish_to_project",AsyncMock())
        monkeypatch.setattr(ticket_log,"mirror_log",AsyncMock())
        yield orch, db
    finally:
        await db.disconnect()


@pytest.mark.asyncio
async def test_rewind_rechecks_same_status_new_run_after_sop_lookup(env):
    orch,db=env
    async def replace_run(*_):
        await db.execute("UPDATE tickets SET active_run_id='next'")
        return False
    orch._is_forward_jump=replace_run
    assert not await orch._rewind_ticket_status("t","p","development","retry")
    assert (await db.fetch_one("SELECT status FROM tickets"))["status"] == "development_done"
    assert not await db.fetch_all("SELECT * FROM ticket_logs")
    orch._publish_ticket_ready.assert_not_awaited()


@pytest.mark.asyncio
async def test_failed_rewind_audit_rolls_back_status(env):
    import sqlite3
    orch,db=env
    await db.execute("CREATE TRIGGER no_audit BEFORE INSERT ON ticket_logs BEGIN SELECT RAISE(ABORT,'audit'); END")
    with pytest.raises(sqlite3.IntegrityError, match="audit"):
        await orch._rewind_ticket_status("t","p","development","retry")
    assert (await db.fetch_one("SELECT status FROM tickets"))["status"] == "development_done"
    orch._publish_ticket_ready.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("status,pid",[("cancelled","p"),("development_done","other")])
async def test_reset_limit_cannot_block_a_terminal_or_another_projects_ticket(env,status,pid):
    orch,db=env
    await db.execute("UPDATE tickets SET status=?",(status,))
    await db.insert("ticket_phase_status",dict(ticket_id="t",phase="development",reset_count=3))
    assert not await orch.reset_phases("t",pid,"development","retry")
    assert (await db.fetch_one("SELECT status FROM tickets"))["status"] == status
    orch.post_milestone_comment.assert_not_awaited()


@pytest.mark.asyncio
async def test_phase_rows_and_layer_audit_rollback_together(env):
    import sqlite3
    orch,db=env
    await db.execute("CREATE TRIGGER no_audit BEFORE INSERT ON ticket_logs BEGIN SELECT RAISE(ABORT,'audit'); END")
    with pytest.raises(sqlite3.IntegrityError,match="audit"):
        await orch.reset_phases("t","p","development","retry")
    assert not await db.fetch_all("SELECT * FROM ticket_phase_status")
    orch._publish_ticket_ready.assert_not_awaited()


@pytest.mark.asyncio
async def test_reset_in_flight_then_exceed_limit(env):
    import json
    orch,db=env
    orch._processing.add("t")
    for _ in range(3):
        assert await orch.reset_phases("t","p","development","retry")
    assert orch._pending_restart["t"]["status"] == "architecture_done"
    assert not await orch.reset_phases("t","p","development","retry")
    assert not orch._pending_restart
    assert (await db.fetch_one("SELECT status FROM tickets"))["status"] == "blocked"
    assert all(x["reset_count"]==3 for x in await db.fetch_all("SELECT reset_count FROM ticket_phase_status"))
    logs=await db.fetch_all("SELECT * FROM ticket_logs ORDER BY rowid")
    assert [json.loads(x["detail"])["reset_count"] for x in logs] == [1,2,3,4]
    assert all(x["layer"]=="harness" and x["requirement_id"]=="r" for x in logs)
    orch.post_milestone_comment.assert_awaited_once()
