"""真实外键、项目范围、排序和历史记录：仓储不能改变调用方选中的行。"""
import pytest

from repositories import requirements, ticket_logs, tickets

pytestmark = pytest.mark.asyncio


async def test_scoped_reads_do_not_return_another_projects_rows(patched_db, seed_data):
    ticket = await tickets.get_by_id(patched_db, "tk-parent")
    req = await requirements.get_by_id(patched_db, "req-001")
    assert ticket["requirement_id"] == req["id"]
    assert ticket == await tickets.get_for_project(patched_db, ticket_id=ticket["id"], project_id="proj-001")
    assert req == await requirements.get_for_project(patched_db, requirement_id=req["id"], project_id="proj-001")
    assert await tickets.get_for_project(patched_db, ticket_id=ticket["id"], project_id="elsewhere") is None
    assert await requirements.get_for_project(patched_db, requirement_id=req["id"], project_id="elsewhere") is None
    assert await tickets.list_for_requirement(patched_db, "absent") == []


async def test_ticket_order_counts_and_latest_rejection(patched_db, seed_data):
    parent = await tickets.get_by_id(patched_db, "tk-parent")
    for ticket_id, order, created in [("third", 2, "01"), ("second", 1, "02"), ("first", 1, "01")]:
        await patched_db.insert("tickets", parent | {
            "id": ticket_id, "sort_order": order, "created_at": created, "status": "pending",
        })
    assert [r["id"] for r in await tickets.list_for_requirement(patched_db, "req-001")] == [
        "tk-parent", "first", "second", "third",
    ]
    counts = {r["status"]: r["count"] for r in await tickets.count_by_status(patched_db, "proj-001")}
    assert counts == {"development_in_progress": 1, "pending": 3}
    assert not await tickets.count_by_status(patched_db, "elsewhere")
    assert await ticket_logs.latest_rejection(patched_db, "tk-parent") is None
    for i, (ticket_id, action) in enumerate([
        ("tk-parent", "reject"), ("tk-parent", "reject"), ("tk-parent", "review"), ("third", "reject"),
    ]):
        await patched_db.insert("ticket_logs", {
            "id": f"l{i}", "ticket_id": ticket_id, "project_id": "proj-001", "action": action,
            "detail": f"entry {i}", "created_at": f"2026-11-27T12:0{i}:00",
        })
    assert await ticket_logs.latest_rejection(patched_db, "tk-parent") == {"detail": "entry 1"}
