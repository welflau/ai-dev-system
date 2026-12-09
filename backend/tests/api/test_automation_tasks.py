"""真实 SQLite 验证自动化任务 API 与调度器；模型、时间和异步派发均可替换。"""
import asyncio
from datetime import datetime
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import HTTPException

from api import automation as api
import automation_scheduler as scheduler
from database import Database
from events import event_manager
from llm_client import llm_client

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def store(monkeypatch):
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        for pid in ("p", "q"):
            await db.insert("projects", {"id":pid, "name":pid, "created_at":"2026-11-27", "updated_at":"2026-11-27"})
        monkeypatch.setattr(api, "db", db)
        monkeypatch.setattr(scheduler, "db", db)
        monkeypatch.setattr(llm_client, "chat", AsyncMock(return_value="x" * 600))
        monkeypatch.setattr(event_manager, "publish_to_project", AsyncMock())
        yield db
    finally:
        await db.disconnect()


def once(pid="p"):
    return api.AutomationTaskCreate(project_id=pid, name="sample", prompt="sample", schedule_type="once",
                                    valid_from="2026-11-27T09:00:00")


async def test_manual_and_scheduled_history_and_project_scope(store, monkeypatch):
    first = await api.create_task(once())
    other = await api.create_task(once("q"))
    tid = first["id"]
    assert [r["id"] for r in (await api.list_tasks("q"))["tasks"]] == [other["id"]]
    assert (await api.disable_task(tid))["enabled"] == 0
    assert (await api.enable_task(tid))["enabled"] == 1
    assert (await api.update_task(tid, api.AutomationTaskUpdate(name="edited")))["name"] == "edited"
    active = []
    create = asyncio.create_task
    def capture(coro):
        active.append(create(coro))
        return active[-1]
    with monkeypatch.context() as patch:
        patch.setattr(asyncio, "create_task", capture)
        assert (await api.run_task_now(tid))["task_id"] == tid
    await asyncio.gather(*active)
    llm_client.chat.side_effect = ValueError("sample")
    await scheduler._run_task(other)
    manual, = (await api.get_recent_runs("p"))["runs"]
    failed, = (await api.get_task_runs(other["id"]))["runs"]
    assert (manual["task_name"], manual["triggered_by"], manual["result_msg"]) == ("edited", "manual", "x" * 500)
    assert (failed["triggered_by"], failed["status"], failed["error_msg"]) == ("auto", "failed", "sample")
    assert (await api.get_task(tid))["last_run_status"] == "success"
    assert [c.args[1] for c in event_manager.publish_to_project.await_args_list] == [
        "automation_task_started", "automation_task_finished", "automation_task_started", "automation_task_finished"]
    await api.delete_task(tid)
    assert not (await api.get_recent_runs("p"))["runs"]
    with pytest.raises(HTTPException) as err:
        await api.get_task_runs(tid)
    assert err.value.status_code == 404


async def test_same_day_once_claimed_once_by_overlapping_ticks(store, monkeypatch):
    task = await api.create_task(once())
    monkeypatch.setattr(scheduler, "_now_utc", lambda: datetime(2026, 11, 27, 10))
    runner = AsyncMock()
    monkeypatch.setattr(scheduler, "_run_task", runner)
    await asyncio.gather(scheduler._tick(), scheduler._tick())
    await asyncio.sleep(0)
    assert runner.await_count == 1
    row = await api.get_task(task["id"])
    assert not row["enabled"] and row["next_run_at"] is None


async def test_explicit_models_stay_local_to_overlapping_requests(monkeypatch):
    from llm_client import LLMClient
    import llm_client as clients

    client = LLMClient({"model": "default", "cli_model": "cli-default"})
    monkeypatch.setattr(clients, "get_effective_llm_client", AsyncMock(return_value=client))
    async def reply(request, messages, temperature, max_tokens):
        await asyncio.sleep(0)
        assert client._pending_requests > 0
        assert client.model == "default" and client.cli_model == "cli-default"
        return request.model, request.cli_model
    monkeypatch.setattr(LLMClient, "_chat", reply)
    assert await asyncio.gather(client.chat([], model="model-a"), client.chat([], model="model-b")) == [
        ("model-a", "model-a"), ("model-b", "model-b")]
    assert client._pending_requests == 0
