"""项目 Git 路由、并发 remote 持久化以及文件响应；git 与 gh 一律以替身运行。"""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio
from fastapi import FastAPI

import github_repos
from actions.chat.create_github_repo import CreateGithubRepoAction
from api import projects, project_git, project_git_files
from database import Database


@pytest_asyncio.fixture
async def workspace(monkeypatch,tmp_path):
    db=Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        await db.insert("projects",dict(id="p",name="p",git_repo_path=str(tmp_path),created_at="now",updated_at="now"))
        git=MagicMock()
        git.repo_exists.return_value=True
        git.list_remotes=AsyncMock(return_value=[])
        git.add_remote=AsyncMock(return_value=True)
        git.resolve_file_path=AsyncMock(return_value="docs/image.png")
        git._repo_path.return_value=tmp_path
        for module in (project_git, project_git_files):
            monkeypatch.setattr(module,"db",db)
            monkeypatch.setattr(module,"_ensure_git_path",lambda _:None)
            monkeypatch.setattr(module,"git_manager",git)
        yield db,git,tmp_path
    finally:
        await db.disconnect()


def test_registered_git_paths_keep_compatible_entry_points():
    app=FastAPI()
    app.include_router(projects.router)
    paths=app.openapi()["paths"]
    assert "get" in paths["/api/projects/{project_id}/git/file-raw"]
    assert "post" in paths["/api/projects/{project_id}/git/ensure-github-and-push"]
    assert projects.get_git_file_raw is project_git_files.get_git_file_raw
    assert projects.git_ensure_github_and_push is project_git.git_ensure_github_and_push


@pytest.mark.asyncio
async def test_concurrent_remote_adds_persist_both_and_sync_origin(workspace):
    db,git,_=workspace
    async def add(name):
        return await project_git.add_git_remote("p",{"name":name,"url":"local-"+name})
    await asyncio.gather(add("origin"),add("backup"))
    row=await db.fetch_one("SELECT git_remote_url,git_remotes FROM projects WHERE id='p'")
    assert row["git_remote_url"]=="local-origin"
    assert {r["name"]:r["url"] for r in json.loads(row["git_remotes"])}=={"origin":"local-origin","backup":"local-backup"}


@pytest.mark.asyncio
async def test_disk_image_and_git_detail_use_project_workspace(workspace):
    _,git,root=workspace
    (root/"docs").mkdir()
    image=root/"docs"/"image.png"
    image.write_bytes(b"sample")
    response=await project_git_files.get_git_file_raw("p","docs/image.png")
    assert str(response.path)==str(image)
    git.get_commit_detail=AsyncMock(return_value={"sha":"123abc"})
    assert await project_git_files.get_git_commit_detail("p","123abc")=={"sha":"123abc"}


@pytest.mark.asyncio
async def test_github_action_and_project_api_share_result_with_stubbed_gh(workspace,monkeypatch):
    db,git,_=workspace
    fake=AsyncMock(return_value=SimpleNamespace(returncode=0,communicate=AsyncMock(return_value=(b"https://github.com/sample/p",b""))))
    monkeypatch.setattr(github_repos.asyncio,"create_subprocess_exec",fake)
    git.set_remote=AsyncMock()
    git.push=AsyncMock(return_value=True)
    result=await CreateGithubRepoAction().run({"repo_name":"p"})
    assert result.success and result.data["git_remote_url"].endswith("/p.git")
    assert "--private" in fake.await_args.args
    response=await project_git.git_ensure_github_and_push("p")
    assert response["remote_url"]=="https://github.com/sample/p"
    assert "--public" in fake.await_args.args
    assert (await db.fetch_one("SELECT git_remote_url FROM projects WHERE id='p'"))["git_remote_url"] == response["remote_url"]
    git.push.assert_awaited_once_with("p",allow_protected=True)
