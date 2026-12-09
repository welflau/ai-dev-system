"""用固定 SOP 和内存库核对需求流水线的卡片、时间和实际查询次数。"""
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from api import requirements as api
from database import Database
from sop import loader

pytestmark = pytest.mark.asyncio
DATE = "2026-11-27T00:00:00Z"


@pytest_asyncio.fixture
async def store(monkeypatch):
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        monkeypatch.setattr(api, "db", db)
        monkeypatch.setattr(loader, "compose_sop", lambda **kwargs: {})
        await db.insert("projects", {"id": "p", "name": "p", "created_at": DATE, "updated_at": DATE})
        await db.insert("requirements", {"id": "r", "project_id": "p", "title": "r", "description": "sample",
                                        "created_at": DATE, "updated_at": DATE, "status": "decomposed"})
        yield db
    finally:
        await db.disconnect()


async def ticket(store, tid, status, **extra):
    await store.insert("tickets", {"id": tid, "requirement_id": "r", "project_id": "p", "title": tid, "status": status,
                                   "created_at": DATE, "updated_at": DATE, **extra})


async def test_pipeline_groups_jobs_logs_warnings_and_placeholders(store):
    empty = await api.get_requirement_pipeline("p", "r")
    assert empty["exec_status"] == "running" and empty["total_tickets"] == 0
    assert [s["key"] for s in empty["stages"]] == ["requirement_analysis", "architecture", "development", "testing", "merge_develop"]
    assert empty["stages"][2]["jobs"][0]["id"] == "expected-development"
    assert empty["stages"][-1]["jobs"][0]["id"] == "expected-merge-r"
    await ticket(store, "t", "development_in_progress", result='{"test_result":{"summary":{"pass_rate":60}}}', started_at=DATE)
    await ticket(store, "ignored", "cancelled")
    await store.insert("ticket_logs", {"id": "log", "project_id": "p", "requirement_id": "r",
                                      "ticket_id": "t", "agent_type": "ProductAgent", "action": "example", "created_at": DATE})
    view = await api.get_requirement_pipeline("p", "r")
    analysis, _, dev, _, _ = view["stages"]
    assert view["logs"][0]["id"] == "log" and analysis["jobs"][0]["log_count"] == 1
    job, = dev["jobs"]
    assert (dev["status"], job["ticket_id"], job["agent"], job["log_count"], dev["has_warning"]) == (
        "running", "t", "DevAgent", 1, True)
    assert [s["ticket_id"] for s in job["subtasks"]] == ["t"] and view["total_tickets"] == 2


async def test_pipeline_selects_start_and_end_by_instant_not_text(store):
    await ticket(store, "early", "development_done", started_at="2026-11-27T08:00:00+08:00",
                 completed_at="2026-11-27T08:20:00+08:00")
    await ticket(store, "late", "development_done", started_at="2026-11-27T00:05:00Z",
                 completed_at="2026-11-27T00:30:00Z")
    job, = (await api.get_requirement_pipeline("p", "r"))["stages"][2]["jobs"]
    assert (job["started_at"], job["completed_at"], job["duration"]) == (
        "2026-11-27T08:00:00+08:00", "2026-11-27T00:30:00Z", 1800)


async def test_read_count_does_not_scale_with_number_of_tickets(store, monkeypatch):
    reads = [AsyncMock(wraps=getattr(store, method)) for method in ("fetch_all", "fetch_one")]
    for method, read in zip(("fetch_all", "fetch_one"), reads):
        monkeypatch.setattr(store, method, read)
    await ticket(store, "one", "pending")
    await api.get_requirement_pipeline("p", "r")
    first = sum(r.await_count for r in reads)
    for r in reads:
        r.reset_mock()
    for tid in ("two", "three", "four"):
        await ticket(store, tid, "pending")
    await api.get_requirement_pipeline("p", "r")
    assert sum(r.await_count for r in reads) == first
