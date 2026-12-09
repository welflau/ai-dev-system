"""列表、按模块看板和统计读同一份项目数据；普通子任务与独立子工单各自计数。"""
import json
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from api import tickets
from database import Database


@pytest_asyncio.fixture
async def workspace(monkeypatch):
    store = Database(":memory:")
    await store.connect()
    monkeypatch.setattr(tickets, "db", store)
    dates = {"created_at":"2026-11-27", "updated_at":"2026-11-27"}
    try:
        await store.init_tables()
        for pid in ("A","B"):
            await store.insert("projects", dict(id=pid, name=pid, **dates))
            await store.insert("requirements", dict(id="r"+pid, project_id=pid, title="需求", description="", **dates))
        for tid, pid, status, parent, priority in (
            ("a","A","waiting_subtasks",None,2), ("b","A","deployed","a",1), ("c","B","cancelled",None,1)
        ):
            await store.insert("tickets", dict(id=tid, project_id=pid, title=tid, requirement_id="r"+pid, module="ui",
                               parent_ticket_id=parent, status=status, priority=priority,
                               result=json.dumps({"test_result":{"summary":{"pass_rate":80}}}), **dates))
        await store.insert("subtasks", dict(id="s", ticket_id="a", title="步骤", **dates))
        yield store
    finally:
        await store.disconnect()


@pytest.mark.asyncio
async def test_ticket_list_filters_sort_counts_and_warns(workspace):
    listing = await tickets.list_tickets("A")
    assert listing["total"] == 2
    assert [(t["id"], t["subtask_count"], t["child_ticket_count"]) for t in listing["tickets"]] == [
        ("b",0,0), ("a",1,1)]
    assert listing["tickets"][1]["has_warning"] and not listing["tickets"][1]["has_error"]
    assert (await tickets.list_tickets("A", module="elsewhere")) == {"tickets": [], "total": 0}
    filtered = await tickets.list_tickets("A", status="deployed", module="ui", requirement_id="rA")
    assert [t["id"] for t in filtered["tickets"]] == ["b"]
    failed = (await tickets.list_tickets("B"))["tickets"][0]
    assert failed["has_error"] and not failed["has_warning"]


@pytest.mark.asyncio
async def test_board_and_stats_keep_project_scope(workspace):
    board = (await tickets.get_board("A", requirement_id="rA"))["board"]
    parent, = board["waiting_subtasks"]
    assert (parent["id"], parent["child_done"], parent["child_total"]) == ("a",1,1)
    assert [r["id"] for r in (await tickets.get_board_by_module("A"))["modules"]["ui"]] == ["b","a"]
    stats = await tickets.get_project_stats("A")
    assert (stats["total_tickets"], stats["completed_tickets"], stats["completion_rate"]) == (2,1,50)
    assert stats["ticket_stats"] == {"deployed":1, "waiting_subtasks":1}
    assert (await tickets.get_project_stats("empty"))["completion_rate"] == 0


@pytest.mark.asyncio
async def test_filtering_out_children_still_counts_them_without_per_ticket_queries(workspace, monkeypatch):
    fetch_rows = AsyncMock(wraps=workspace.fetch_all)
    fetch_row = AsyncMock(wraps=workspace.fetch_one)
    monkeypatch.setattr(workspace, "fetch_all", fetch_rows)
    monkeypatch.setattr(workspace, "fetch_one", fetch_row)
    rows = (await tickets.list_tickets("A", status="waiting_subtasks"))["tickets"]
    assert [(r["id"], r["child_ticket_count"]) for r in rows] == [("a", 1)]
    assert fetch_rows.await_count + fetch_row.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["17", "null", '{"a":true}', '"a"'])
async def test_graph_invalid_dependency_json_shape_does_not_create_edges(workspace,bad):
    await workspace.update("tickets",{"dependencies":bad},"id=?",("b",))
    graph=await tickets.get_ticket_graph("A","rA")
    assert {x["id"] for x in graph["nodes"]} == {"a","b"}
    assert graph["edges"] == [{"source":"a","target":"b","type":"parent_child"}]
    await workspace.update("tickets",{"dependencies":'["a","c"]'},"id=?",("b",))
    assert (await tickets.get_ticket_graph("A"))["edges"][-1] == {"source":"a","target":"b","type":"dependency"}


@pytest.mark.asyncio
async def test_subtask_update_requires_its_ticket_and_preserves_completion_date(workspace):
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as error:
        await tickets.update_subtask("b","s","completed")
    assert error.value.status_code == 404
    await tickets.update_subtask("a","s","completed")
    item=(await tickets.list_subtasks("a"))["subtasks"][0]
    assert item["completed_at"] and item["status"]=="completed"
    await tickets.update_subtask("a","s")
    assert (await tickets.list_subtasks("a"))["subtasks"][0]["completed_at"] == item["completed_at"]


@pytest.mark.asyncio
async def test_current_actions_and_basic_edit_keep_project_scope(workspace,monkeypatch):
    from fastapi import HTTPException
    from models import TicketUpdate
    monkeypatch.setattr(tickets, "load_ticket_pending_gate",AsyncMock(return_value=None))
    await workspace.execute("UPDATE tickets SET current_action='build' WHERE id IN ('b','c')")
    assert await tickets.get_tickets_current_actions("A","a, b,b,c") == {"items":{"b":"build"}}
    with pytest.raises(HTTPException) as error:
        await tickets.get_ticket_current_action("A","c")
    assert error.value.status_code == 404
    result=await tickets.update_ticket("A","b",TicketUpdate(title="新标题",priority=0,use_aigc=False))
    assert (result["title"],result["priority"],result["use_aigc"],result["status"]) == ("新标题",0,0,"deployed")
