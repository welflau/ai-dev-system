"""只使用替身进程和端口探针，验证托管服务与 CLI 事件按项目隔离。"""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import HTTPException

from api import chat
from database import Database
from services.chat import cli_tasks as tasks, environment_services as services
from services.chat.cli_state import state


@pytest_asyncio.fixture
async def env(monkeypatch):
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        monkeypatch.setattr(tasks, "db", db)
        send = AsyncMock()
        monkeypatch.setattr(tasks.event_manager, "publish", send)
        monkeypatch.setattr(services, "_probe_local_port", AsyncMock(return_value=False))
        # 所有系统进程调用先封死；单个测试可提供自己的替身。
        monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(side_effect=AssertionError("unexpected exec")))
        monkeypatch.setattr(asyncio, "create_subprocess_shell", AsyncMock(side_effect=AssertionError("unexpected shell")))
        yield db, send
    finally:
        await asyncio.sleep(0)
        for tid in list(state.tasks):
            if state.tasks[tid].get("project_id") in ("fixture-a","fixture-b"):
                state.forget(tid)
                state.tasks.pop(tid)
        await db.disconnect()


async def event(name, tid, pid="fixture-a", **fields):
    return await chat.cli_task_event(chat._CliTaskEventRequest(event_type=name, project_id=pid, data={"task_id":tid, **fields}))


@pytest.mark.asyncio
async def test_late_line_or_completion_cannot_revive_a_cancelled_task(env):
    db, send = env
    await event("cli_task_start","fixture-job")
    await event("cli_task_line","fixture-job",line="第一行")
    with pytest.raises(HTTPException):
        await event("cli_task_line","fixture-job","fixture-b",line="其他项目")
    with pytest.raises(HTTPException):
        await chat.global_cancel_cli_task("fixture-job")
    result = await chat.cancel_cli_task("fixture-a","fixture-job")
    assert result == {"ok":True,"killed":False,"status":"cancelled"}
    await event("cli_task_done","fixture-job")
    await event("cli_task_line","fixture-job",line="结束后的输出")
    assert state.tasks["fixture-job"]["output_lines"] == ["第一行","[已停止]"]
    row = await db.fetch_one("SELECT status,output FROM cli_task_log WHERE id='fixture-job'")
    assert row == {"status":"cancelled","output":"第一行\n[已停止]"}
    assert send.await_args.args[2]["status"] == "cancelled"
    assert [c.args[0] for c in send.await_args_list] == ["project:fixture-a"] * 3


@pytest.mark.asyncio
async def test_external_listening_port_never_killed_or_restarted(env, monkeypatch):
    monkeypatch.setattr(services,"_probe_local_port",AsyncMock(return_value=True))
    res = await chat.stop_project_env_service("fixture-a", chat._EnvServiceStopRequest(port=5173))
    assert res == {"ok":False,"running":True,"task_id":""}
    with pytest.raises(HTTPException) as err:
        await chat.start_project_env_service("fixture-a",chat._EnvServiceStartRequest(command="fixture",port=5173,force_restart=True))
    assert err.value.status_code == 409
    asyncio.create_subprocess_exec.assert_not_awaited()
    asyncio.create_subprocess_shell.assert_not_awaited()


@pytest.mark.asyncio
async def test_fake_managed_process_cancel_survives_pump_cleanup(env, monkeypatch):
    db, send = env
    ended = asyncio.Event()
    class Process:
        returncode = None
        pid = 123
        async def lines(self):
            yield b"ready\n"
            await ended.wait()
        def terminate(self):
            self.returncode = 1
            ended.set()
        async def wait(self):
            await ended.wait()
            return self.returncode
    proc = Process()
    proc.stdout = proc.lines()
    monkeypatch.setattr(asyncio,"create_subprocess_shell",AsyncMock(return_value=proc))
    monkeypatch.setattr(tasks, "sys", SimpleNamespace(platform="fixture"))
    req = chat._RunBgCommandRequest(command="fixture", project_id="fixture-a",startup_wait_s=0.5)
    result = await services.run_bg_command(req,port=5173)
    tid = result["task_id"]
    assert result["status"] == "running" and result["stdout_tail"] == "ready"
    assert state.for_port("fixture-a",5173)["task_id"] == tid and state.for_port("fixture-b",5173) is None
    with pytest.raises(HTTPException) as err:
        await chat.stop_project_env_service("fixture-b",chat._EnvServiceStopRequest(task_id=tid))
    assert err.value.status_code == 404 and proc.returncode is None
    canceled = await chat.cancel_cli_task("fixture-a",tid)
    assert canceled["killed"]
    await asyncio.sleep(0)
    assert state.managed("fixture-a",tid) is None
    assert (await db.fetch_one("SELECT status FROM cli_task_log WHERE id=?", (tid,)))["status"] == "cancelled"
    assert [c.args[2]["status"] for c in send.await_args_list if c.args[1]=="cli_task_done"] == ["cancelled"]
