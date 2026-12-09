"""项目删除需要保持外键检查和运行中的其他项目。所有删除均在内存库。"""
import pytest
import pytest_asyncio
from fastapi import HTTPException

from api import projects as api
from database import Database
from runtime_facade import get_orchestrator

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def two_projects(monkeypatch):
    store = Database(":memory:")
    await store.connect()
    try:
        await store.init_tables()
        monkeypatch.setattr(api, "db", store)
        orch = get_orchestrator()
        monkeypatch.setattr(orch, "_project_active", {"p": {"p"}, "q": {"q"}})
        monkeypatch.setattr(orch, "_processing", {"p", "q"})
        for pid in ("p", "q"):
            dated = dict(created_at="now", updated_at="now")
            await store.insert("projects", dict(id=pid, name=pid, **dated))
            await store.insert("requirements", dict(id=pid, project_id=pid, title=pid, description="", **dated))
            await store.insert("tickets", dict(id=pid, requirement_id=pid, project_id=pid, title=pid, **dated))
            await store.insert("ticket_phase_status", dict(ticket_id=pid, phase="dev"))
            await store.insert("automation_tasks", dict(id=pid, project_id=pid, name=pid, prompt=pid, **dated))
            await store.insert("automation_runs", dict(id=pid, task_id=pid, started_at="now", created_at="now"))
            await store.insert("chat_messages", dict(id=pid, project_id=pid, role="user", content=pid, created_at="now"))
        yield store, orch
    finally:
        await store.disconnect()


async def test_project_delete_cleans_descendants_and_keeps_other_project(two_projects):
    store, orch = two_projects
    assert await api.delete_project("p") == {"message": "项目已删除"}
    assert await store.fetch_all("PRAGMA foreign_key_check") == []
    for table, column in (("tickets", "id"), ("chat_messages", "id"), ("automation_runs", "id"),
                          ("automation_tasks", "id"), ("ticket_phase_status", "ticket_id")):
        assert await store.fetch_all(f"SELECT {column} FROM {table}") == [{column: "q"}]
    assert orch._processing == {"q"} and orch._project_active == {"q": {"q"}}
    with pytest.raises(HTTPException) as err:
        await api.delete_project("p")
    assert err.value.status_code == 404


async def test_late_failure_rolls_back_and_keeps_runtime_schedule(two_projects):
    store, orch = two_projects
    await store.execute("CREATE TRIGGER busy BEFORE DELETE ON projects BEGIN SELECT RAISE(ABORT,'busy'); END")
    with pytest.raises(HTTPException) as err:
        await api.delete_project("p")
    assert err.value.status_code == 500
    assert await store.fetch_one("SELECT id FROM chat_messages WHERE id='p'") == {"id": "p"}
    assert await store.fetch_one("PRAGMA foreign_keys") == {"foreign_keys": 1}
    assert orch._processing == {"p", "q"} and orch._project_active == {"p": {"p"}, "q": {"q"}}
