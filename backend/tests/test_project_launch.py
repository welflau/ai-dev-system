"""同一项目在破冰卡、环境状态与 MCP 端口发现中使用一致的启动入口。"""
import json
from unittest.mock import AsyncMock

import pytest

from actions.chat.propose_project_icebreak import _inspect_existing_repo
from api import chat
from config import settings
from mcp_client import _collect_candidate_mcp_ports
from project_launch import detect_launch_entries


@pytest.mark.asyncio
async def test_project_entrypoints_across_consumers(tmp_path, monkeypatch):
    backend = tmp_path / "backend"
    frontend = tmp_path / "frontend"
    backend.mkdir()
    frontend.mkdir()
    (backend / "main.py").write_text("# FastAPI\n# port=8000", encoding="utf-8")
    (frontend / "package.json").write_text(json.dumps({
        "scripts": {"dev": "vite --port 5188"}, "devDependencies": {"vite": "1"},
    }), encoding="utf-8")
    entries = _inspect_existing_repo(str(tmp_path))["launch_entries"]
    assert [(entry["kind"], entry["port"], entry["cwd"]) for entry in entries] == [
        ("backend", 8000, str(backend)), ("frontend", 5188, str(frontend)),
    ]
    # 「排除 ADS 自身端口」排除的是 ADS 实际监听的那个端口（settings.PORT），不是固定的 8000：
    # ADS 默认端口已改为 8008，项目自己的后端开在 8000 是另一个服务，要保留为候选。
    monkeypatch.setattr(settings, "PORT", 8123)
    candidates = _collect_candidate_mcp_ports(str(tmp_path))
    assert 5188 in candidates and 8000 in candidates
    monkeypatch.setattr(settings, "PORT", 8000)
    assert _collect_candidate_mcp_ports(str(tmp_path)) == [5188]
    monkeypatch.setattr(settings, "PORT", 8123)

    monkeypatch.setattr(chat.project_repo, "find_repo_location", AsyncMock(return_value={"git_repo_path": str(tmp_path)}))
    from services.chat import environment_services
    monkeypatch.setattr(environment_services, "_probe_local_port", AsyncMock(side_effect=lambda port: port == 5188))
    monkeypatch.setattr(environment_services, "_find_bg_task_for_port", lambda *args: None)
    response = await chat.get_project_env_services_status("example")
    assert {p: item["running"] for p, item in response["services"].items()} == {"8000": False, "5188": True}


def test_empty_and_incomplete_project(tmp_path):
    assert detect_launch_entries(tmp_path) == {"entry_files": [], "launch_entries": []}
    (tmp_path / "package.json").write_text("{", encoding="utf-8")
    assert detect_launch_entries(tmp_path) == {"entry_files": ["package.json"], "launch_entries": []}
