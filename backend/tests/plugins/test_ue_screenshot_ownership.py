"""截图产物归属：并发启动只接受自己命令中指定且已写完的 PNG。"""
import asyncio
import base64
from io import StringIO
from pathlib import Path
import re
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from plugins.ue5 import command_trace
from plugins.ue5.actions import ue_screenshot


PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+6Dp8AAAAASUVORK5CYII=")


def setup(tmp_path, monkeypatch, create):
    up = tmp_path / "Demo.uproject"
    up.touch()
    exe = tmp_path / "Engine/Binaries/Win64/UnrealEditor.exe"
    exe.parent.mkdir(parents=True)
    exe.touch()
    info = SimpleNamespace(path=str(tmp_path), version="5", to_dict=lambda: {"version":"5"})
    monkeypatch.setattr(ue_screenshot, "verify_engine", lambda path: info)
    names = []
    shots = tmp_path / "Saved/Screenshots/WindowsEditor"
    shots.mkdir(parents=True)
    (shots / "someone-else.png").write_bytes(PNG)

    def spawn(command, **kw):
        name = re.search(r"filename=(ue_preview_\w+\.png);", command[-1]).group(1)
        names.append(name)
        if create is not None:
            (shots / name).write_bytes(create)
        proc = Mock(stdout=StringIO("log\n"), pid=123, returncode=0)
        proc.poll.return_value = 0
        return proc

    monkeypatch.setattr(subprocess, "Popen", spawn)
    monkeypatch.setattr(command_trace, "seal_ue_command", AsyncMock(side_effect=lambda ctx, result, **kw: result))
    monkeypatch.setattr(command_trace, "emit_ue_step", AsyncMock())
    return {"engine_path":str(tmp_path),"uproject_path":str(up),"output_dir":str(tmp_path / "out")}, names


@pytest.mark.asyncio
@pytest.mark.parametrize("partial", [None, PNG[:-8]])
async def test_skips_other_requests_and_incomplete_png(tmp_path, monkeypatch, partial):
    ctx, _ = setup(tmp_path, monkeypatch, partial)
    result = await ue_screenshot.UEScreenshotAction().run(ctx)
    assert not result.success and result.data["status"] == "no_screenshot"
    assert not list((tmp_path / "out").iterdir())


@pytest.mark.asyncio
async def test_simultaneous_screenshots_have_independent_destinations(tmp_path, monkeypatch):
    ctx, names = setup(tmp_path, monkeypatch, PNG)
    results = await asyncio.gather(*(ue_screenshot.UEScreenshotAction().run(ctx) for _ in range(2)))
    assert len(set(names)) == 2
    for result, name in zip(results, names):
        assert result.success and result.data["screenshot_count"] == 1
        path, = map(Path, result.data["screenshots"])
        assert path.name == name and path.parent == tmp_path / "out" and path.read_bytes() == PNG
