"""Automation 真入口 + 内存输出；不启动编辑器，不写命令库。"""
from io import StringIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
import subprocess

import pytest

from plugins.ue5 import command_trace
from plugins.ue5.actions import ue_playtest


def editor(tmp_path, monkeypatch, text, code):
    up = tmp_path / "Demo.uproject"
    for path in (up, tmp_path / "Engine/Binaries/Win64/UnrealEditor-Cmd.exe",
                 tmp_path / "Binaries/Win64/UnrealEditor-Demo.dll"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    engine = SimpleNamespace(path=str(tmp_path), version="5", type="test", to_dict=lambda: {"version":"5"})
    monkeypatch.setattr(ue_playtest, "verify_engine", lambda _: engine)
    proc = Mock(stdout=StringIO(text), returncode=code, pid=123)
    proc.poll.return_value = None
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kw: proc)
    trace = AsyncMock(side_effect=lambda ctx, result, **kw: result)
    monkeypatch.setattr(command_trace, "seal_ue_command", trace)
    monkeypatch.setattr(command_trace, "emit_ue_step", AsyncMock())
    return {"engine_path":str(tmp_path),"uproject_path":str(up)}, proc, trace


COMPLETE = "LogAutomationController: Test Completed. Result={Passed} Name={Project.Sample}"
FAILED = COMPLETE.replace("Passed", "Failed")
NO_MATCH = "LogAutomationCommandLine: Display: No automation tests matched 'Project.'"
MISSING = "module 'ExampleModule' could not be loaded"


@pytest.mark.asyncio
@pytest.mark.parametrize("text,code,status", [
    (COMPLETE, 0, "success"), (FAILED, 0, "playtest_failed"), (NO_MATCH, 1, "success"),
    ("", 1, "error"), ("", 0, "error"), ("Fatal error: crashed", -1073741819, "error"),
    (NO_MATCH + "\nFatal error: crashed", 1, "error"),
    ("x"*9000 + "\n" + MISSING + "\n" + "x"*9000, 1, "error"),
    (MISSING + "\n" + NO_MATCH, 0, "error"),
    (COMPLETE, 1, "playtest_failed"),
], ids=["complete","failed","no-match","empty-error","empty-zero","crash","fatal-after-no-match","mid-log-module","missing-before-no-match","bad-exit"])
async def test_process_result_uses_automation_evidence(tmp_path, monkeypatch, text, code, status):
    ctx, _, trace = editor(tmp_path, monkeypatch, text, code)
    result = await ue_playtest.UEPlaytestAction().run(ctx)
    assert result.data["status"] == status and result.success == (status == "success")
    assert result.data["exit_code"] == code
    assert trace.await_args.kwargs["ok"] == result.success
    assert trace.await_args.kwargs["output"] == text
    if MISSING in text:
        assert result.data["module_load_errors"] == ["ExampleModule"]


@pytest.mark.asyncio
@pytest.mark.parametrize("text,status", [(COMPLETE, "playtest_failed"), ("", "error")])
async def test_stdout_closed_but_process_did_not_exit(tmp_path, monkeypatch, text, status):
    ctx, proc, trace = editor(tmp_path, monkeypatch, text, None)
    proc.wait.side_effect = [subprocess.TimeoutExpired("fake", 1), -1]
    result = await ue_playtest.UEPlaytestAction().run(ctx)
    assert not result.success and result.data["timed_out"] and result.data["status"] == status
    assert trace.await_args.kwargs["status"] == "timeout"
    proc.kill.assert_called_once()
