"""离线运行打包入口；所有启动、编辑器输出和回写均为替身。"""
import asyncio
from io import StringIO
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from plugins.ue5 import command_trace
from plugins.ue5.actions import ue_compile_check, ue_package


def fixture(tmp_path, monkeypatch, lines, exit_code=0):
    uproject = tmp_path / "Demo.uproject"
    uproject.touch()
    uat = tmp_path / "Engine/Build/BatchFiles/RunUAT.bat"
    uat.parent.mkdir(parents=True)
    uat.touch()
    engine = SimpleNamespace(path=str(tmp_path), type="source", version="5.4", to_dict=lambda: {"path": str(tmp_path)})
    monkeypatch.setattr(ue_package, "verify_engine", lambda path: engine)
    proc = Mock(pid=123, stdout=StringIO(lines), returncode=exit_code)
    proc.poll.return_value = None  # 模拟仍持有的子进程；不查询或终止系统 PID。
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: proc)
    monkeypatch.setattr(command_trace, "emit_ue_step", AsyncMock())
    async def seal(ctx, result, **kwargs):
        return result
    monkeypatch.setattr(command_trace, "seal_ue_command", seal)
    return {"engine_path": str(tmp_path), "uproject_path": str(uproject)}, proc


@pytest.mark.asyncio
async def test_log_sink_failure_does_not_drop_progress_or_parser_lines(tmp_path, monkeypatch):
    ctx, _ = fixture(tmp_path, monkeypatch, "compile  \r\nWARNING: old header\nERROR: bad target\n", 1)
    progress = AsyncMock()
    ctx.update(log_callback=AsyncMock(side_effect=RuntimeError("sink closed")), _ticket_progress_cb=progress)
    result = await ue_package.UEPackageAction().run(ctx)
    assert not result.success and result.data["status"] == "package_failed"
    assert result.data["errors"] == ["ERROR: bad target"] and result.data["warnings"] == ["WARNING: old header"]
    assert [args.args[0] for args in progress.await_args_list] == ["compile  ", "WARNING: old header", "ERROR: bad target"]


@pytest.mark.asyncio
async def test_cancelling_output_consumer_stops_its_child(tmp_path, monkeypatch):
    ctx, proc = fixture(tmp_path, monkeypatch, "compile\n")
    entered = asyncio.Event()
    async def slow_sink(line):
        entered.set()
        await asyncio.Future()
    ctx["_ticket_progress_cb"] = slow_sink
    task = asyncio.create_task(ue_package.UEPackageAction().run(ctx))
    try:
        await asyncio.wait_for(entered.wait(), 2)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    proc.kill.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("rc, lines, status", [
    (0, "building\n", "success"),
    (1, "", "error"),
    (0, "C:\\Demo\\main.cpp(7): error C2065: missing symbol\n", "compile_failed"),
    (2, "unrecognized build failure\n", "compile_failed"),
])
async def test_compile_preserves_diagnostics_and_trace(tmp_path, monkeypatch, rc, lines, status):
    ctx, proc = fixture(tmp_path, monkeypatch, lines, rc)
    engine = SimpleNamespace(path=str(tmp_path), version="5.4", type="source", has_ubt=True)
    monkeypatch.setattr(ue_compile_check, "verify_engine", lambda path: engine)
    ubt = tmp_path / "Fake UBT.exe"
    monkeypatch.setattr(ue_compile_check, "get_ubt_path", lambda path: ubt)
    spawn = Mock(return_value=proc)
    monkeypatch.setattr(ue_compile_check.UECompileCheckAction, "spawn_tool", spawn)
    seals = []
    async def seal(ctx, result, **meta):
        seals.append(meta)
        return result
    monkeypatch.setattr(command_trace, "seal_ue_command", seal)
    result = await ue_compile_check.UECompileCheckAction().run(dict(ctx, single_files=["one.cpp", "skip.cpp"]))
    cmd, = spawn.call_args.args
    assert cmd[:4] == [str(ubt), "DemoEditor", "Win64", "Development"]
    assert cmd[-1] == "-SingleFile=one.cpp" and "-SingleFile=skip.cpp" not in cmd
    assert result.data["status"] == status and result.success == (status == "success")
    assert bool(result.error) == (status == "error")
    if "C2065" in lines:
        assert result.data["errors"][0]["line"] == 7
    meta, = seals
    assert (meta["output"], meta["exit_code"], meta["ok"]) == (lines.rstrip("\n"), rc, result.success)
    assert meta["cwd"] == str(tmp_path)
    command_trace.emit_ue_step.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [FileNotFoundError("not found"), PermissionError("denied")])
async def test_package_spawn_failure_logs_one_terminal_result(tmp_path, monkeypatch, error):
    ctx, _ = fixture(tmp_path, monkeypatch, "")
    monkeypatch.setattr(ue_package.UEPackageAction, "spawn_tool", Mock(side_effect=error))
    seals = []
    async def seal(ctx, result, **meta):
        seals.append(meta)
        return result
    monkeypatch.setattr(command_trace, "seal_ue_command", seal)
    result = await ue_package.UEPackageAction().run(ctx)
    meta, = seals
    assert not result.success and meta["exit_code"] == -1 and meta["status"] == "error"
    assert "RunUAT" in result.message and type(error).__name__ in meta["output"]
