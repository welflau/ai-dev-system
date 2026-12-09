"""使用内存库和确定性的离线路线图，验证手排里程碑、关联和重新生成。"""
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import BackgroundTasks, HTTPException

from api import milestones as api
from database import Database
from models import MilestoneCreate
import llm_client

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def store(monkeypatch):
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        monkeypatch.setattr(api, "db", db)
        monkeypatch.setattr(llm_client, "llm_client", SimpleNamespace(is_configured=False))
        for pid in ("p","q"):
            await db.insert("projects", {"id":pid,"name":pid,"created_at":"2026-11-27","updated_at":"2026-11-27"})
        yield db
    finally:
        await db.disconnect()


async def test_regeneration_preserves_manual_links_and_old_rows_until_commit(store):
    await api.generate_roadmap_for_project("p","sample","")
    old = (await api.list_milestones("p"))["milestones"]
    assert len(old) == 5
    manual = (await api.create_milestone("p", MilestoneCreate(title="manual")))["id"]
    for rid, mid in (("r1", manual),("r2", old[0]["id"])):
        await store.insert("requirements",{"id":rid,"project_id":"p","milestone_id":mid,"title":"x","description":"x",
                                          "created_at":"2026-11-27","updated_at":"2026-11-27"})
    async def regenerate():
        background = BackgroundTasks()
        await api.generate_milestones("p", background)
        await background()
    await store.execute("CREATE TRIGGER fail_roadmap BEFORE INSERT ON milestones WHEN NEW.sort_order=2 "
                        "BEGIN SELECT RAISE(ABORT,'unavailable'); END")
    await regenerate()
    listed = (await api.list_milestones("p"))["milestones"]
    assert {r["id"] for r in listed} == {manual, *(row["id"] for row in old)}
    assert sum(r["requirement_count"] for r in listed) == 2
    await store.execute("DROP TRIGGER fail_roadmap")
    await regenerate()
    listed = (await api.list_milestones("p"))["milestones"]
    assert len(listed) == 6 and not {r["id"] for r in listed} & {r["id"] for r in old}
    assert next(r for r in listed if r["id"] == manual)["requirement_count"] == 1
    with pytest.raises(HTTPException) as err:
        await api.delete_milestone("q", manual)
    assert err.value.status_code == 404
    await api.delete_milestone("p", manual)
    assert (await store.fetch_one("SELECT milestone_id FROM requirements WHERE id='r1'"))["milestone_id"] is None


async def test_weighted_progress_and_dated_end_with_offset(store):
    key = (await api.create_milestone("p",MilestoneCreate(title="manual", planned_end="2020-01-01T12:00:00+08:00")))["id"]
    await store.insert("requirements",{"id":"r","project_id":"p","milestone_id":key,"title":"x","description":"x",
                                      "created_at":"2026-11-27","updated_at":"2026-11-27"})
    for tid, status in (("t1","testing_done"), ("t2","development_done"), ("t3","architecture_done"), ("t4","pending")):
        await store.insert("tickets", {"id":tid,"project_id":"p","requirement_id":"r","title":"x","status":status,
                                      "created_at":"2026-11-27","updated_at":"2026-11-27"})
    await api.update_milestone_progress("p", key)
    row, = (await api.list_milestones("p"))["milestones"]
    assert row["progress"] == 50 and row["status"] == "delayed" and row["actual_start"]
