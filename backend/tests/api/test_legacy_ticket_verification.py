"""未挂载旧验证接口按真实迁移库读写；不为旧枚举名称补造新状态。"""
import sqlite3
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import HTTPException

from api import verification
from database import Database
from events import event_manager


@pytest_asyncio.fixture
async def env(monkeypatch):
    db=Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        dates=dict(created_at="2026-11-27",updated_at="2026-11-27")
        await db.insert("projects",dict(id="p",name="p",**dates))
        await db.insert("requirements",dict(id="r",project_id="p",title="r",description="",**dates))
        await db.insert("tickets",dict(id="t",project_id="p",requirement_id="r",title="t",status="development_done",
                       verification_status="required",**dates))
        monkeypatch.setattr(verification,"db",db)
        publish=AsyncMock()
        monkeypatch.setattr(event_manager,"publish_to_project",publish)
        yield db,publish
    finally:
        await db.disconnect()


def decision(ok=True):
    return verification.TicketVerification(approved=ok,verified_by="operator",notes="review note")


@pytest.mark.asyncio
@pytest.mark.parametrize("ok,expected",[(True,"review_in_progress"),(False,"development_in_progress")])
async def test_legacy_decision_uses_persisted_state_and_real_audit(env,ok,expected):
    db,publish=env
    assert (await verification.get_pending_verification_tickets("p"))["total"]==1
    assert (await verification.get_ticket_verification("t"))["history"]==[]
    result=await verification.verify_ticket("t",decision(ok))
    view=await verification.get_ticket_verification("t")
    assert result["new_status"]==view["current_status"]==expected
    assert (view["verified_by"],view["verification_notes"])==("operator","review note")
    log,=view["history"]
    assert (log["requirement_id"],log["from_status"],log["to_status"])==("r","development_done",expected)
    assert publish.await_args.args[:2]==("p","ticket_verified")
    with pytest.raises(HTTPException):
        await verification.verify_ticket("t",decision(not ok))
    assert len((await verification.get_ticket_verification("t"))["history"])==1


@pytest.mark.asyncio
async def test_unavailable_legacy_target_and_pending_default_leave_ticket_untouched(env):
    db,publish=env
    await db.execute("UPDATE tickets SET status='testing_done'")
    with pytest.raises(HTTPException) as conflict:
        await verification.verify_ticket("t",decision())
    assert conflict.value.status_code==409
    await db.execute("UPDATE tickets SET verification_status='pending'")
    with pytest.raises(HTTPException) as pending:
        await verification.verify_ticket("t",decision(False))
    assert pending.value.status_code==400
    assert not await db.fetch_all("SELECT id FROM ticket_logs")
    publish.assert_not_awaited()


@pytest.mark.asyncio
async def test_failed_legacy_audit_rolls_back_reviewer_fields_and_status(env):
    db,publish=env
    await db.execute("CREATE TRIGGER no_audit BEFORE INSERT ON ticket_logs BEGIN SELECT RAISE(ABORT,'audit'); END")
    with pytest.raises(sqlite3.IntegrityError,match="audit"):
        await verification.verify_ticket("t",decision())
    row=await db.fetch_one("SELECT status,verification_status,verified_by FROM tickets")
    assert row=={"status":"development_done","verification_status":"required","verified_by":None}
    publish.assert_not_awaited()
