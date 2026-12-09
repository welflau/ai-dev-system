"""本地模型缓存、CLI 模型探测及参数解析的离线兼容用例。"""
import asyncio
import json
from pathlib import Path
import shutil
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import llm_client as lc


def test_cache_priority_and_independent_builtin_choices(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    store = tmp_path / ".codebuddy" / "local_storage"
    store.mkdir(parents=True)
    (store / "model.info").write_text(json.dumps([{"data": {"agents": [{"models": ["a", "a", "b"]}]}}]))
    choices = lc.get_cli_model_options()
    assert choices["codebuddy"] == ["a", "b"]
    choices["claude"].clear()
    assert lc.get_cli_model_options()["claude"]
    monkeypatch.setitem(lc._CLI_MODEL_RUNTIME, "codebuddy", ["fresh"])
    assert lc.get_cli_model_options()["codebuddy"] == ["fresh"]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,stdout,args,expected", [
    ("cursor", b"Available models:\na-v1 - Model A\nb-v2 - Model B\nTip: pick one", ["--list-models"], ["a-v1", "b-v2"]),
    ("claude", b"Currently supported: (a, b, a)", ["--help"], ["a", "b"]),
    ("agy", b"Fetching available models...\na-v1\tModel A\nb-v2\tModel B\na-v1\tModel A", ["models"], ["a-v1", "b-v2"]),
])
async def test_refresh_keeps_order_and_updates_shared_cache(monkeypatch, tmp_path, mode, stdout, args, expected):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(shutil, "which", lambda _: "fixture.exe")
    monkeypatch.setattr(lc.LLMClient, "_resolve_cmd", staticmethod(lambda cmd, kind: ["fixture-bin", kind]))
    spawn = AsyncMock(return_value=SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(stdout, b""))))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setitem(lc._CLI_MODEL_RUNTIME, mode, [])
    result = await lc.fetch_cli_models(mode, "fixture-cli")
    assert result["source"] == "live" and result["models"] == expected
    assert lc.get_cli_model_options()[mode] == expected
    assert list(spawn.await_args.args) == ["fixture-bin", mode, *args]


@pytest.mark.asyncio
async def test_custom_and_missing_tool_never_start_process(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(shutil, "which", lambda _: None)
    spawn = AsyncMock()
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    assert (await lc.fetch_cli_models("custom"))["models"] == []
    result = await lc.fetch_cli_models("claude", "fixture-missing")
    assert not result["ok"] and result["models"] == lc.CLI_MODEL_OPTIONS["claude"]
    spawn.assert_not_awaited()
