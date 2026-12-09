"""回收站对真实路由使用内存库：关联、执行保护、批量事务、保留证据与恢复。"""
import sqlite3
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI

from api import tickets
from database import Database
from repositories import artifacts, requirement_lifecycle, requirements
from repositories import tickets as repo


@pytest_asyncio.fixture
async def workspace(monkeypatch):
    store = Database(":memory:")
    await store.connect()
    stamp = dict(created_at="2026-11-28", updated_at="2026-11-28")
    monkeypatch.setattr(tickets, "db", store)
    publish = AsyncMock()
    monkeypatch.setattr(tickets.event_manager, "publish_to_project", publish)
    try:
        await store.init_tables()
        for pid in ("p", "q"):
            await store.insert("projects", dict(id=pid, name=pid, **stamp))
            await store.insert("requirements", dict(id="r"+pid, title="需求", description="", project_id=pid, **stamp))
        for tid, title, state, deps, pid in (
            ("a","分镜","pending","[]","p"), ("b","配音","cancelled",'["a"]',"p"),
            ("c","成片","blocked","[]","p"), ("other","其他项目","pending","[]","q"),
        ):
            await store.insert("tickets", dict(id=tid, title=title, status=state, dependencies=deps,
                               project_id=pid, requirement_id="r"+pid, **stamp))
        app = FastAPI()
        app.include_router(tickets.router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as web:
            yield store, web, publish
    finally:
        await store.disconnect()


TRASH = "/api/projects/p/ticket-trash"


@pytest.mark.asyncio
async def test_candidates_explain_dependencies_and_distinguish_tracking_loss_from_live_generation(workspace):
    store, web, _ = workspace
    await store.update("tickets", {"parent_ticket_id":"b"}, "id=?", ("c",))
    await store.insert("ai_gen_tasks", dict(id="v", kind="video", provider="lightai", project_id="p",
                       ticket_id="a", status="running", created_at="old", updated_at="old"))
    async def preview():
        return {r["id"]:r for r in (await web.get(TRASH+"?candidates=true")).json()["tickets"]}
    rows = await preview()
    assert rows["a"]["requires"] == ["b"] and rows["b"]["requires"] == ["c"]
    assert rows["a"]["blocked_reason"] and not rows["a"]["tracking_lost"]
    batch = {"ticket_ids":["a","b","c"]}
    assert (await web.post(TRASH, json=batch)).status_code == 409
    await store.update("ai_gen_tasks", {"status":"tracking_lost"}, "id=?", ("v",))
    rows = await preview()
    assert not rows["a"]["blocked_reason"] and rows["a"]["tracking_lost"]
    assert (await web.post(TRASH, json={"ticket_ids":["a","b"]})).status_code == 409
    assert (await web.post(TRASH, json=batch)).status_code == 200
    assert (await web.post(TRASH+"/restore", json=batch)).status_code == 200
    assert await store.fetch_one("SELECT status FROM ai_gen_tasks WHERE id='v'") == {"status":"tracking_lost"}


@pytest.mark.asyncio
async def test_delete_restore_scope_dependencies_history_and_views(workspace, tmp_path):
    store, web, _ = workspace
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"fixture")
    await store.insert("artifacts", dict(id="art", project_id="p", requirement_id="rp", ticket_id="a",
                       type="video", path=str(clip), created_at="2026-11-28"))
    await store.execute("UPDATE tickets SET result='kept' WHERE id='a'")
    assert {r["id"] for r in (await web.get(TRASH+"?candidates=true")).json()["tickets"]} == {"a","b","c"}
    conflict = await web.post(TRASH, json={"ticket_ids":["a"]})
    assert conflict.status_code == 409 and "配音" in conflict.json()["detail"]
    assert (await web.post(TRASH, json={"ticket_ids":["b","other"]})).status_code == 409
    assert (await web.get(TRASH)).json()["tickets"] == []
    result = await web.post(TRASH, json={"ticket_ids":["a","b","a"]})
    assert result.status_code == 200 and result.json()["ticket_ids"] == ["a","b"]
    assert (await web.get("/api/projects/p/tickets/a")).status_code == 404
    assert [r["id"] for r in (await tickets.list_tickets("p"))["tickets"]] == ["c"]
    assert {r["id"] for rows in (await tickets.get_board("p"))["board"].values() for r in rows} == {"c"}
    assert (await tickets.get_project_stats("p"))["total_tickets"] == 1
    assert [r["id"] for r in (await tickets.get_ticket_graph("p"))["nodes"]] == ["c"]
    assert [r["id"] for r in await requirements.tickets_with_child_counts(store,"p","rp")] == ["c"]
    assert not await repo.pending_for_dispatch(store, ["trashed"], [])
    assert {r["id"]:r["previous_status"] for r in (await web.get(TRASH)).json()["tickets"]} == {
        "a":"pending", "b":"cancelled"}
    assert (await web.get(TRASH.replace("/p/", "/q/"))).json()["tickets"] == []
    assert (await requirement_lifecycle.rerun(store,"p","rp"))["tickets_reset"] == 1
    needed = await web.post(TRASH+"/restore", json={"ticket_ids":["b"]})
    assert needed.status_code == 409 and "分镜" in needed.json()["detail"]
    assert (await web.post(TRASH+"/restore", json={"ticket_ids":["a","b"]})).status_code == 200
    assert (await repo.get_by_id(store,"a"))["result"] == "kept"
    assert (await repo.get_by_id(store,"b"))["status"] == "cancelled"
    assert [x["path"] for x in await artifacts.for_ticket(store,"a")] == [str(clip)]
    assert clip.read_bytes() == b"fixture"
    assert [r["action"] for r in await store.fetch_all("SELECT action FROM ticket_logs WHERE ticket_id='a' ORDER BY rowid")] == [
        "ticket_trashed", "ticket_trash_restored"]


@pytest.mark.asyncio
@pytest.mark.parametrize("guard", ["status","active_run_id","current_action","queued_video","child"])
async def test_conflict_leaves_whole_selection_in_place(workspace, guard):
    store, web, publish = workspace
    if guard == "queued_video":
        await store.insert("ai_gen_tasks", dict(id="video", kind="video", provider="test", project_id="p",
                           ticket_id="c", status="waiting", created_at="today", updated_at="today"))
    elif guard == "child":
        await store.update("tickets", {"parent_ticket_id":"c"}, "id=?", ("a",))
    else:
        await store.update("tickets", {guard:"development_in_progress" if guard == "status" else "active"}, "id=?", ("c",))
    result = await web.post(TRASH, json={"ticket_ids":["b","c"]})
    assert result.status_code == 409
    assert (await web.get(TRASH)).json()["tickets"] == []
    assert not await store.fetch_all("SELECT id FROM ticket_logs")
    publish.assert_not_awaited()


@pytest.mark.asyncio
async def test_batch_rolls_back_if_second_audit_write_fails(workspace):
    store, web, publish = workspace
    await store.execute("CREATE TRIGGER fail_second BEFORE INSERT ON ticket_logs WHEN new.ticket_id='b' "
                        "BEGIN SELECT RAISE(ABORT, 'audit failed'); END")
    with pytest.raises(sqlite3.IntegrityError, match="audit failed"):
        await web.post(TRASH, json={"ticket_ids":["a","b"]})
    assert (await web.get(TRASH)).json()["tickets"] == []
    assert not await store.fetch_all("SELECT id FROM ticket_logs")
    publish.assert_not_awaited()
