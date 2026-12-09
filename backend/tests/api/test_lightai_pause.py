import asyncio
import json
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import HTTPException

import database
from database import Database
from services import lightai_pause as pause, ticket_operator_actions as ops
from utils import now_iso

pytestmark = pytest.mark.asyncio
pid,tid = "p","t"
stage = "director_batch_gen_in_progress"
trigger = "director_clip_trial_done"
stages = [{"id":"director_batch_gen","trigger_on":trigger}]


@pytest_asyncio.fixture
async def store(monkeypatch):
    d=Database(":memory:")
    await d.connect()
    try:
        await d.init_tables()
        monkeypatch.setattr(database,"db",d)
        dates=dict(created_at=now_iso(),updated_at=now_iso())
        await d.insert("projects",dict(id=pid,name="test",**dates))
        await d.insert("requirements",dict(id="r",project_id=pid,title="demo",description="",**dates))
        await d.insert("tickets",dict(id=tid,project_id=pid,requirement_id="r",title="demo",status=stage,
                                     active_run_id="run",**dates))
        await d.insert("ticket_logs",dict(id="assign",project_id=pid,ticket_id=tid,action="assign",
                 agent_type="SkillAgent",from_status=trigger,to_status=stage,created_at=now_iso(),
                 detail=json.dumps({"dispatch_run_id":"run"})))
        yield d
    finally:
        await d.disconnect()


async def ticket(d):
    return await d.fetch_one("select * from tickets where id=?",(tid,))


async def test_pause_is_per_dispatch_and_only_verifiably_resumes_once(store):
    ctx={"project_id":pid,"ticket_id":tid,"dispatch_run_id":"run"}
    assert not await pause.stop({**ctx,"dispatch_run_id":"stale"},"auth")
    assert await pause.stop(ctx,"auth")
    t=await ticket(store)
    p=await pause.current(store,pid,t)
    assert (t["status"],t["active_run_id"],p["target"],p["reason"])==("blocked",None,trigger,"auth")
    assert await pause.dispatch_stopped(ctx)
    with pytest.raises(HTTPException,match="手动"):
        await ops.unblock(store,pid,tid,t,"pending",load_stages=None,blocked_from=None)
    with pytest.raises(HTTPException,match="暂停"):
        await ops.set_status(store,pid,tid,t,"pending")
    with pytest.raises(HTTPException,match="保持暂停"):
        await pause.resume(store,pid,t,p["pause_id"],stages,probe=AsyncMock(return_value={"status":"error","message":"401"}))
    assert (await ticket(store))["status"]=="blocked"
    ready=asyncio.Event()
    received=0
    async def success():
        nonlocal received
        received+=1
        if received==2:ready.set()
        await asyncio.wait_for(ready.wait(),3)
        return {"status":"ok"}
    notify=AsyncMock()
    result=await asyncio.gather(*(pause.resume(store,pid,t,p["pause_id"],stages,probe=success,notify=notify)
                                 for _ in range(2)),return_exceptions=True)
    assert sum(isinstance(r,HTTPException) and r.status_code==409 for r in result)==1
    notify.assert_awaited_once_with(pid,tid)
    assert (await ticket(store))["status"]==trigger
    assert (await store.fetch_one("select count(*) n from ticket_logs where action='unblock'"))["n"]==1


async def test_ambiguous_submission_requires_supplier_evidence(store):
    await pause.stop({"project_id":pid,"ticket_id":tid,"dispatch_run_id":"run"},"unknown")
    t=await ticket(store);p=await pause.current(store,pid,t)
    check=AsyncMock(return_value={"status":"ok"})
    assert p["requires_reconciliation"]
    with pytest.raises(HTTPException,match="核查"):
        await pause.resume(store,pid,t,p["pause_id"],stages,probe=check)
    check.assert_not_awaited()
    assert (await ticket(store))["status"]=="blocked"


async def test_legacy_pause_only_for_confirmed_failed_submission_in_latest_attempt(store):
    stamp=now_iso()
    await store.insert("ai_gen_tasks",dict(id="job",kind="video",project_id=pid,ticket_id=tid,provider="lightai",
                    source="director",status="failed",created_at=stamp,updated_at=stamp,
                    error="LightAI 创建视频任务失败: HTTP 401"))
    await store.update("tickets",{"status":"blocked"},"id=?",(tid,))
    await store.insert("ticket_logs",dict(id="block",project_id=pid,ticket_id=tid,action="blocked",from_status=stage,
                                         to_status="blocked",created_at=now_iso()))
    t=await ticket(store)
    assert (await pause.current(store,pid,t))["job_id"]=="job"
    await store.update("ai_gen_tasks",{"error":"content rejected"},"id=?",("job",))
    assert await pause.current(store,pid,t) is None


async def test_media_skill_cancels_after_cli_writes_pause(store):
    stopped=asyncio.Event()
    async def media():
        try:
            assert await pause.stop({"project_id":pid,"ticket_id":tid,"dispatch_run_id":"run"},"auth")
            await asyncio.Event().wait()
        finally:
            stopped.set()
    announce=AsyncMock()
    result=await asyncio.wait_for(pause.run_until_paused(store,pid,tid,"run",media(),announce),5)
    assert stopped.is_set() and result["pause_announced"]
    announce.assert_awaited_once()
