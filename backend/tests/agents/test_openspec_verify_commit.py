"""用假 CLI 暂停在校验返回前，以真实 SQLite 检查条件提交。"""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

import capability_check, database, runtime_facade
from agents.test import TestAgent as VerifyAgent


@pytest_asyncio.fixture
async def env(monkeypatch, tmp_path):
    db=database.Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        dates=dict(created_at="now",updated_at="now")
        await db.insert("projects",dict(id="p",name="p",**dates))
        await db.insert("requirements",dict(id="r",project_id="p",title="r",description="",**dates))
        await db.insert("tickets",dict(id="t",project_id="p",requirement_id="r",title="t",status="testing_in_progress",
                                       active_run_id="first",openspec_stage="applied",**dates))
        e=SimpleNamespace(db=db,rc=1,other=None,ctx={"project_id":"p","ticket_id":"t","repo_path":str(tmp_path)},
                          agent=VerifyAgent.__new__(VerifyAgent))
        orch=SimpleNamespace(post_milestone_comment=AsyncMock(),_add_layer_log=AsyncMock())
        e.comment=orch.post_milestone_comment
        async def communicate():
            if e.other:
                await db.update("tickets",e.other,"id=?",("t",))
            return b"checked",None
        def process(*_,**__):
            return SimpleNamespace(returncode=e.rc,stdin=None,communicate=communicate)
        e.launch=AsyncMock(side_effect=process)
        monkeypatch.setattr(database,"db",db)
        monkeypatch.setattr(runtime_facade,"get_orchestrator",lambda:orch)
        monkeypatch.setattr(capability_check,"has_openspec",AsyncMock(return_value=True))
        monkeypatch.setattr(capability_check,"ticket_has_specs",lambda *_:True)
        monkeypatch.setattr(capability_check,"get_openspec_cli",lambda:"openspec")
        monkeypatch.setattr(asyncio,"create_subprocess_shell",e.launch)
        monkeypatch.setattr(asyncio,"create_subprocess_exec",e.launch)
        yield e
    finally:
        await db.disconnect()


@pytest.mark.asyncio
@pytest.mark.parametrize("rc,other",[(1,{"status":"cancelled"}),(0,{"active_run_id":"next"}),(0,{"openspec_stage":"archived"})])
async def test_late_cli_result_cannot_modify_new_state_or_publish(env,rc,other):
    env.rc,env.other=rc,other
    assert not await env.agent._run_openspec_verify(env.ctx)
    row=await env.db.fetch_one("SELECT status,openspec_stage FROM tickets")
    assert row=={"status":other.get("status","testing_in_progress"),"openspec_stage":other.get("openspec_stage","applied")}
    assert not await env.db.fetch_all("SELECT id FROM ticket_logs")
    env.comment.assert_not_awaited()


@pytest.mark.asyncio
async def test_foreign_ticket_never_launches_validation(env):
    assert not await env.agent._run_openspec_verify({**env.ctx,"project_id":"elsewhere"})
    env.launch.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("rc,soft,status,stage,action",[(0,False,"testing_in_progress","verified","openspec_verify"),
                         (1,False,"blocked","applied","openspec_verify_failed"),(1,True,"deployed","applied","openspec_verify_failed")])
async def test_matching_result_writes_one_spec_audit_then_comments(env,rc,soft,status,stage,action):
    env.rc=rc
    if soft:
        await env.db.execute("UPDATE tickets SET status='deployed'")
    assert await env.agent._run_openspec_verify(env.ctx,block_on_fail=not soft) is (rc==0)
    assert await env.db.fetch_one("SELECT status,openspec_stage FROM tickets")=={"status":status,"openspec_stage":stage}
    assert await env.db.fetch_all("SELECT action,layer,requirement_id FROM ticket_logs")==[
        {"action":action,"layer":"spec","requirement_id":"r"}]
    env.comment.assert_awaited_once()


@pytest.mark.asyncio
async def test_failed_audit_cannot_block_or_send_comment(env):
    await env.db.execute("CREATE TRIGGER no_log BEFORE INSERT ON ticket_logs BEGIN SELECT RAISE(ABORT,'audit'); END")
    assert not await env.agent._run_openspec_verify(env.ctx)
    assert (await env.db.fetch_one("SELECT status FROM tickets"))["status"]=="testing_in_progress"
    env.comment.assert_not_awaited()
