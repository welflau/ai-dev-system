"""临时目录加 Git 替身；仅检查建仓或导入之前的操作选择，不调用真实 Git。"""
from unittest.mock import AsyncMock, Mock
from types import SimpleNamespace

import pytest

from actions.chat import create_project


def git(tmp_path):
    return SimpleNamespace(REPO_DIRS=["src"], _run_git=AsyncMock(return_value=(0, "", "")),
                           clone=AsyncMock(return_value=True), set_remote=AsyncMock(return_value=True),
                           push=AsyncMock(return_value=True), set_project_path=Mock(), _repo_path=lambda _:tmp_path)


@pytest.mark.asyncio
@pytest.mark.parametrize("marker", ["plain", "repo", "worktree"])
async def test_import_does_not_modify_existing_sources(tmp_path, marker):
    manager = git(tmp_path)
    (tmp_path / "keep.txt").write_bytes(b"original")
    if marker == "repo":
        (tmp_path / ".git").mkdir()
    elif marker == "worktree":
        (tmp_path / ".git").write_text("gitdir: ../data", encoding="utf8")
    result = await create_project._prepare_repository(manager, "pid", tmp_path, "Demo", "", "https://example.test/demo", True)
    assert result.status == "imported" and result.pushed is False
    manager._run_git.assert_not_awaited()
    manager.clone.assert_not_awaited()
    manager.push.assert_not_awaited()
    assert manager.set_remote.await_count == int(marker != "plain")
    assert (tmp_path / "keep.txt").read_bytes() == b"original" and not (tmp_path / "README.md").exists()


@pytest.mark.asyncio
async def test_cloned_repository_does_not_push(tmp_path):
    manager = git(tmp_path)
    result = await create_project._prepare_repository(manager, "pid", tmp_path, "Demo", "", "https://example.test/demo", False)
    assert result.status == "cloned" and not result.pushed
    manager._run_git.assert_not_awaited()
    manager.push.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("remote", [True, False])
async def test_empty_workspace_never_pushes_or_replaces_failed_clone(tmp_path, remote):
    manager = git(tmp_path)
    manager.clone.return_value = False
    if remote:
        with pytest.raises(RuntimeError, match="克隆未完成"):
            await create_project._prepare_repository(manager, "pid", tmp_path, "Demo", "描述", "https://example.test/demo", True)
        manager._run_git.assert_not_awaited()
        manager.push.assert_not_awaited()
        return
    result = await create_project._prepare_repository(manager, "pid", tmp_path, "Demo", "描述",
                                                      "https://example.test/demo" if remote else "", True)
    assert [call.args[1] for call in manager._run_git.await_args_list] == ["init", "add", "commit"]
    assert (tmp_path / "README.md").read_text("utf8") == "# Demo\n\n描述\n"
    assert manager.push.await_count == int(remote) and result.pushed == remote


@pytest.mark.asyncio
async def test_git_error_does_not_register_as_created(tmp_path, monkeypatch):
    manager = git(tmp_path)
    manager._run_git.return_value = (1, "", "no permission")
    store = AsyncMock()
    monkeypatch.setattr(create_project, "git_manager", manager)
    monkeypatch.setattr(create_project, "db", store)
    result = await create_project.CreateProjectAction().run({"name":"Demo", "local_repo_path":str(tmp_path)})
    assert not result.success and "no permission" in result.data["message"]
    store.insert.assert_not_awaited()
    manager.push.assert_not_awaited()

@pytest.mark.asyncio
async def test_import_registers_local_workspace_without_remote_work(tmp_path, monkeypatch):
    from database import Database
    manager = git(tmp_path)
    store = Database(":memory:")
    await store.connect()
    try:
        await store.init_tables()
        (tmp_path / "preserve.txt").write_text("keep", encoding="utf8")
        monkeypatch.setattr(create_project, "git_manager", manager)
        monkeypatch.setattr(create_project, "db", store)
        monkeypatch.setattr(create_project, "_schedule_setup", Mock())
        monkeypatch.setattr(create_project, "_deploy_ucp", Mock(return_value=None))
        monkeypatch.setattr(create_project, "_first_project_card", AsyncMock(return_value=None))
        result = await create_project.CreateProjectAction().run({"name":"已有工程", "local_repo_path":str(tmp_path),
                    "git_remote_url":"https://example.test/demo", "traits":["platform:web"]})
        assert result.success and result.data["repo_setup"] == "imported"
        assert "失败" not in result.data["message"] and not result.data["push_success"]
        row = await store.fetch_one("SELECT name,git_repo_path FROM projects WHERE id=?", (result.data["project_id"],))
        assert row == {"name":"已有工程", "git_repo_path":str(tmp_path)}
        manager._run_git.assert_not_awaited()
    finally:
        await store.disconnect()


@pytest.mark.asyncio
async def test_failed_clone_with_partial_files_does_not_initialize(tmp_path):
    manager = git(tmp_path)
    async def incomplete(*args):
        (tmp_path / "partial.txt").write_text("unfinished", encoding="utf8")
        return False
    manager.clone.side_effect = incomplete
    with pytest.raises(RuntimeError, match="克隆未完成"):
        await create_project._prepare_repository(manager, "pid", tmp_path, "Demo", "", "https://example.test/demo", True)
    manager._run_git.assert_not_awaited()
    manager.push.assert_not_awaited()
