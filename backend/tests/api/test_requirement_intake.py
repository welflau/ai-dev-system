"""用真实临时数据库验证需求的确认、暂停、竞争和项目归属。"""
import asyncio
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import BackgroundTasks, HTTPException

from api import chat, requirements as api
from database import Database
from models import RequirementCreate
import requirement_submission as flow


@pytest_asyncio.fixture
async def env(monkeypatch):
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        for pid in ("p", "q"):
            await db.insert("projects", dict(id=pid, name=pid, created_at="now", updated_at="now"))
        events = AsyncMock()
        worker = SimpleNamespace(handle_requirement=AsyncMock())
        monkeypatch.setattr(api, "db", db)
        monkeypatch.setattr(chat, "db", db)
        monkeypatch.setattr(api.event_manager, "publish_to_project", events)
        monkeypatch.setattr(api, "get_orchestrator", lambda: worker)
        monkeypatch.setattr(flow, "get_orchestrator", lambda: worker)
        yield db, events, worker
    finally:
        await asyncio.sleep(0)
        await db.disconnect()


def request(**changes):
    return chat.ConfirmRequirementRequest(**{"title": "相同_%", "description": "正文", **changes})


async def card(db, mid, sid="one", pid="p", title="相同_%"):
    await db.insert("chat_messages", dict(id=mid, project_id=pid, session_id=sid, role="assistant", content="草稿",
                    action_type="confirm_requirement", action_state="pending", action_data=json.dumps({"title": title}),
                    created_at="now"))


@pytest.mark.asyncio
@pytest.mark.parametrize("explicit", [True, False])
async def test_confirm_consumes_one_card_even_on_double_click(env, explicit):
    db, events, worker = env
    await card(db, "target")
    await card(db, "similar", title="相同_%加字")
    await card(db, "different", sid="two")
    req = request(paused=True, source_session_id="one", source_message_id="target" if explicit else None)
    results = await asyncio.gather(*(chat.confirm_create_requirement("p", req) for _ in range(2)), return_exceptions=True)
    assert sum(isinstance(r, HTTPException) and r.status_code == 409 for r in results) == 1
    row, = await db.fetch_all("SELECT id,source_message_id,source_session_id,status FROM requirements")
    assert (row["source_message_id"], row["source_session_id"], row["status"]) == ("target", "one", "paused")
    updated, = await db.fetch_all("SELECT action_data,action_result FROM chat_messages WHERE action_state='executed'")
    assert json.loads(updated["action_data"]) == next(r for r in results if isinstance(r, dict))
    assert json.loads(updated["action_result"])["requirement_id"] == row["id"]
    assert await db.fetch_all("SELECT action,to_status FROM ticket_logs") == [{"action":"create", "to_status":"paused"}]
    assert [c.args[1] for c in events.await_args_list] == ["requirement_created"]
    worker.handle_requirement.assert_not_called()


@pytest.mark.asyncio
async def test_foreign_card_rejected_before_write(env):
    db, events, worker = env
    await card(db, "foreign", pid="q")
    with pytest.raises(HTTPException) as exc:
        await chat.confirm_create_requirement("p", request(source_message_id="foreign"))
    assert exc.value.status_code == 409
    assert not await db.fetch_all("SELECT id FROM requirements")
    events.assert_not_called()


async def material(db, mid, pid, sid):
    await db.insert("session_materials", dict(id=mid, project_id=pid, session_id=sid, name=mid, rel_path=mid,
                    public_url="/"+mid, created_at="now", updated_at="now"))


@pytest.mark.asyncio
async def test_material_links_and_promotion_commit_with_own_card(env):
    db, _, _ = env
    await card(db, "source")
    for mid, pid, sid in (("mine", "p", "one"), ("private", "q", "one"), ("elsewhere", "p", "two")):
        await material(db, mid, pid, sid)
    req = request(source_message_id="source", material_ids=["mine","private","elsewhere"], paused=True)
    await db.execute("CREATE TRIGGER deny BEFORE INSERT ON ticket_logs BEGIN SELECT RAISE(ABORT,'no audit'); END")
    with pytest.raises(sqlite3.IntegrityError, match="no audit"):
        await chat.confirm_create_requirement("p", req)
    assert not await db.fetch_all("SELECT id FROM requirements")
    assert not await db.fetch_all("SELECT id FROM session_materials WHERE status='promoted'")
    assert not await db.fetch_all("SELECT id FROM chat_messages WHERE action_state='executed'")
    await db.execute("DROP TRIGGER deny")
    result = await chat.confirm_create_requirement("p", req)
    assert result["description"] == "正文\n\n[mine](/mine)"
    assert await db.fetch_all("SELECT id,promoted_id FROM session_materials WHERE status='promoted'") == [
        {"id":"mine", "promoted_id":result["requirement_id"]}]


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [True, False])
async def test_create_event_sees_submitted_and_cancellation_wins(env, cancel):
    db, events, worker = env
    observed = []
    async def watch(pid, name, payload):
        row = await db.fetch_one("SELECT status FROM requirements WHERE project_id=?", (pid,))
        observed.append((name, row["status"]))
        if cancel and name == "requirement_created":
            await api.cancel_requirement(pid, payload["id"])
    events.side_effect = watch
    tasks = BackgroundTasks()
    data = await api.create_requirement("p", RequirementCreate(title="表单", description="内容"), tasks)
    assert observed[:2] == [("log_added","submitted"),("requirement_created","submitted")]
    if cancel:
        assert observed[2:] == [("log_added","cancelled")]
        assert data["status"] == "cancelled" and not tasks.tasks
    else:
        assert observed[2:] == [("log_added","analyzing"),("requirement_analyzing","analyzing")]
        assert data["status"] == "analyzing" and len(tasks.tasks) == 1
        await tasks()
        worker.handle_requirement.assert_awaited_once_with("p", data["id"])


@pytest.mark.asyncio
async def test_manual_analysis_claim_and_cancel_audit(env):
    db, events, worker = env
    await db.insert("requirements", dict(id="r", project_id="p", title="R", description="D", created_at="now", updated_at="now"))
    tasks = BackgroundTasks()
    result = await asyncio.gather(*(api.decompose_requirement("p", "r", tasks) for _ in range(3)))
    assert sum(x["message"] == "需求分析已启动" for x in result) == 1
    assert len(tasks.tasks) == 1
    await db.execute("CREATE TRIGGER deny BEFORE INSERT ON ticket_logs BEGIN SELECT RAISE(ABORT,'no cancel'); END")
    with pytest.raises(sqlite3.IntegrityError, match="no cancel"):
        await api.cancel_requirement("p", "r")
    assert await db.fetch_one("SELECT status FROM requirements") == {"status":"analyzing"}
    assert [c.args[1] for c in events.await_args_list] == ["log_added", "requirement_analyzing"]


@pytest.mark.asyncio
async def test_unrelated_project_rows_excluded_from_detail_and_counts(env):
    db, _, _ = env
    await db.insert("requirements", dict(id="r", project_id="p", title="R", description="D", created_at="now", updated_at="now"))
    for tid, pid, parent in (("mine","p",None), ("foreign","q","mine")):
        await db.insert("tickets", dict(id=tid, project_id=pid, requirement_id="r", parent_ticket_id=parent,
                        title=tid, created_at="now", updated_at="now"))
        await db.insert("ticket_logs", dict(id=tid, project_id=pid, requirement_id="r", action="create", created_at="now"))
    listed = await api.list_requirements("p", "submitted")
    assert listed["total"] == 1 and listed["requirements"][0]["ticket_count"] == 1
    detail = await api.get_requirement("p", "r")
    assert [(t["id"], t["child_ticket_count"]) for t in detail["tickets"]] == [("mine", 0)]
    assert [l["id"] for l in detail["logs"]] == ["mine"]
