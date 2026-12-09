"""临时部署目录与假 Git，验证环境读取中的分支同步和运行状态。"""
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from agents.deploy import DeployAgent
from api.projects import get_project_environments
from ci.strategies.web import WebCIStrategy
from git_manager import git_manager

pytestmark = pytest.mark.asyncio


async def test_status_respects_dev_head_and_dirty_deploy_checkout(patched_db, seed_data, monkeypatch, tmp_path):
    pid = "proj-001"
    for name, branch in [("dev", "stale"), ("test", "develop"), ("prod", "main")]:
        folder = tmp_path / name
        folder.mkdir()
        await patched_db.insert("project_environments", dict(id=name, project_id=pid, env_type=name,
                              branch=branch, deploy_path=str(folder), status="running",
                              created_at="2026-11-27"))
    (tmp_path / "test" / "index.html").write_text("ready")
    monkeypatch.setattr(DeployAgent, "_preview_servers", {(pid, "dev"): object()})
    heads = {str(tmp_path / name): head for name, head in [("dev", "work"), ("test", "old"), ("prod", "dirty")]}
    monkeypatch.setattr(git_manager, "get_branch_at_path", AsyncMock(side_effect=lambda path: heads[path]))
    checked_out = []
    async def git(path, command, arg):
        if command == "status":
            return 0, " M note.txt" if path == str(tmp_path / "prod") else "", ""
        checked_out.append((path, command, arg))
        heads[path] = arg
        return 0, "", ""
    monkeypatch.setattr(git_manager, "_run_git", git)
    rows = (await get_project_environments(pid))["environments"]
    assert [(r["env_type"], r["status"], r["current_branch"]) for r in rows] == [
        ("dev", "running", "work"), ("test", "running", "develop"), ("prod", "inactive", "dirty")]
    assert checked_out == [(str(tmp_path / "test"), "checkout", "develop")]
    persisted = await patched_db.fetch_all("SELECT env_type, branch, status FROM project_environments ORDER BY env_type")
    assert persisted[0]["branch"] == "work" and persisted[1]["status"] == "inactive"
    enriched = await WebCIStrategy().get_all_environments(pid)
    assert [r["current_branch"] for r in enriched] == ["work", "develop", "dirty"]
    assert all(r["display_name"] and r["name"] == r["env_type"] for r in enriched)


@pytest.mark.parametrize("read", [get_project_environments, WebCIStrategy().get_all_environments])
async def test_unknown_project_preserves_404(patched_db, read):
    with pytest.raises(HTTPException) as exc:
        await read("absent")
    assert exc.value.status_code == 404
