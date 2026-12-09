"""真实工作树、索引和提交，而非 git 命令字符串。"""
import subprocess
from unittest.mock import AsyncMock

import pytest

from git_manager import GitManager
from git_policy import GitPolicy, new_policy, policy_for
from services.project_repository_setup import _prepare_repository


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, encoding="utf8").strip()


@pytest.mark.skipif(not hasattr(subprocess, "CREATE_NO_WINDOW"), reason="Windows console behaviour")
@pytest.mark.asyncio
async def test_ci_branch_poll_starts_git_without_a_console(workspace, monkeypatch):
    import ci_pipeline

    root, manager = workspace
    expected = git(root, "rev-parse", "trunk")[:12]
    original_popen = subprocess.Popen
    git_flags = []

    def watch(args, **kwargs):
        if args[:2] == ["git", "rev-parse"]:
            git_flags.append(kwargs.get("creationflags", 0))
        return original_popen(args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", watch)
    monkeypatch.setattr(ci_pipeline, "git_manager", manager)
    assert await ci_pipeline.CIPipelineRunner()._get_branch_head("p", "trunk") == expected
    assert git_flags and all(flags & subprocess.CREATE_NO_WINDOW for flags in git_flags)


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    git(tmp_path, "init", "-b", "trunk")
    git(tmp_path, "config", "user.name", "Test")
    git(tmp_path, "config", "user.email", "test@localhost")
    for path in ("shared.txt", "staged.txt", "other.txt"):
        (tmp_path / path).write_text("base")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "base")
    manager = GitManager()
    manager.set_project_path("p", str(tmp_path))
    monkeypatch.setattr(manager, "_record_git_command", AsyncMock())
    return tmp_path, manager


@pytest.mark.asyncio
async def test_candidate_selftest_and_delivery_preserve_unrelated_work(workspace):
    from actions.self_test import SelfTestAction
    root, manager = workspace
    (root / "staged.txt").write_text("my staged note")
    git(root, "add", "staged.txt")
    files = {"index.html": '<html><script src="src/app.js"></script></html>'}
    ctx = {"repo_path": str(root), "project_id": "p", "module": "backend", "_files": files}
    before = git(root, "status", "--porcelain")
    check = await SelfTestAction().run(ctx)
    assert not check.data["self_test"]["passed"]
    assert "src/app.js" in str(check.data["self_test"]["checks"])
    assert before == git(root, "status", "--porcelain")
    files["src/app.js"] = "document.title = 'ready';"
    check = await SelfTestAction().run(ctx)
    assert check.data["self_test"]["passed"] and before == git(root, "status", "--porcelain")
    res = await manager.deliver("p", files, "ticket", policy=GitPolicy("local"), author="DevAgent")
    assert res["commit_hash"] and git(root, "diff", "--cached", "--name-only") == "staged.txt"
    assert set(git(root, "show", "--format=", "--name-only", "HEAD").splitlines()) == set(files)


@pytest.mark.asyncio
async def test_scoped_commit_preserves_index_and_worktree(workspace):
    root, manager = workspace
    (root / "staged.txt").write_text("staged human edit")
    git(root, "add", "staged.txt")
    (root / "staged.txt").write_text("also unstaged")
    (root / "other.txt").write_text("not staged")
    before = git(root, "diff", "--cached"), git(root, "diff")
    manager.push = AsyncMock(side_effect=AssertionError)
    res = await manager.deliver("p", {"shared.txt":"ticket", "new[1].txt":"new"}, "ticket",
                                media={"shot.png":b"binary"}, policy=GitPolicy("local"), author="Agent")
    assert res["commit_hash"] and not res["push_attempted"]
    assert set(git(root, "show", "--format=", "--name-only", "HEAD").splitlines()) == {"shared.txt", "new[1].txt", "shot.png"}
    assert before == (git(root, "diff", "--cached"), git(root, "diff"))
    assert git(root, "branch", "--show-current") == "trunk"


@pytest.mark.asyncio
@pytest.mark.parametrize("staged", [False, True])
async def test_overlapping_edit_stops_whole_delivery(workspace, staged):
    root, manager = workspace
    (root / "shared.txt").write_text("user edit")
    if staged:
        git(root, "add", "shared.txt")
    before = git(root, "status", "--porcelain"), git(root, "rev-parse", "HEAD")
    with pytest.raises(RuntimeError, match="shared.txt"):
        await manager.deliver("p", {"new.txt":"new", "shared.txt":"candidate"}, "ticket",
                              policy=GitPolicy("local"), author="Agent")
    assert before == (git(root, "status", "--porcelain"), git(root, "rev-parse", "HEAD"))
    assert (root / "shared.txt").read_text() == "user edit" and not (root / "new.txt").exists()


@pytest.mark.asyncio
async def test_import_and_manual_report_never_run_git(workspace):
    root, manager = workspace
    before = git(root, "rev-parse", "HEAD"), git(root, "branch", "--list")
    manager._run_git = AsyncMock(side_effect=AssertionError)
    pol = new_policy(root)
    assert pol == GitPolicy("manual")
    await _prepare_repository(manager, "p", root, "Game", "", "", True, policy=pol)
    await manager.deliver("p", {"docs/REPORT.md":"report"}, "report", author="agent", policy=pol)
    assert (root / "docs/REPORT.md").is_file() and before == (git(root, "rev-parse", "HEAD"), git(root, "branch", "--list"))
    manager._run_git.assert_not_called()


@pytest.mark.asyncio
async def test_workspace_ci_does_not_checkout_or_merge(workspace, monkeypatch):
    import ci_pipeline as ci
    root, manager = workspace
    (root / "src").mkdir()
    (root / "src/broken.py").write_text("def :")
    runner = ci.CIPipelineRunner()
    monkeypatch.setattr(ci, "git_manager", manager)
    manager._run_git = AsyncMock(side_effect=AssertionError)
    runner._fail_build = AsyncMock()
    await runner._run_workspace_build("build", "p", "develop_build")
    assert runner._fail_build.await_args.args[3][-1]["passed"] is False
    (root / "src/broken.py").write_text("answer = 42")
    success = AsyncMock(return_value=True)
    monkeypatch.setattr(ci.ci_builds, "update_running", success)
    monkeypatch.setattr(ci.event_manager, "publish_to_project", AsyncMock())
    await runner._run_workspace_build("build", "p", "develop_build")
    assert success.await_args.args[-1]["status"] == "success"
    manager._run_git.assert_not_called()


def test_defaults_and_legacy(tmp_path):
    assert new_policy(tmp_path) == GitPolicy("local")
    assert new_policy(tmp_path, "remote") == GitPolicy("manual")
    assert policy_for({"mode":"auto"}) == GitPolicy("managed", True)
    assert policy_for({"mode":"manual"}) == GitPolicy("manual")
    assert not policy_for({"git_workflow":"managed", "git_auto_push":0}).push


@pytest.mark.asyncio
async def test_chat_export_respects_manual_and_rollback_keeps_unrelated_index(workspace):
    from types import SimpleNamespace
    from services.chat.confirmed_writes import save_document
    root, manager = workspace
    start = git(root, "rev-parse", "HEAD")
    req = SimpleNamespace(filename="docs/chat.md", content="draft", session_id=None)
    saved = await save_document(manager, "p", {"git_workflow":"manual"}, req)
    assert saved["commit"] is None and git(root, "rev-parse", "HEAD") == start
    await manager.deliver("p", {"generated.txt":"one"}, "ticket", policy=GitPolicy("local"), author="Agent")
    (root / "staged.txt").write_text("human")
    git(root, "add", "staged.txt")
    rollback = await manager.revert_paths("p", ["generated.txt"], base_ref=start, commit=True)
    assert rollback["commit_hash"] and not (root / "generated.txt").exists()
    assert git(root, "diff", "--cached", "--name-only") == "staged.txt"


@pytest.mark.asyncio
async def test_manual_rollback_changes_only_the_worktree(workspace):
    root, manager = workspace
    start = git(root, "rev-parse", "HEAD")
    await manager.deliver("p", {"new.txt": "generated", "shared.txt": "generated"},
                          "ticket", policy=GitPolicy("local"), author="Agent")
    head = git(root, "rev-parse", "HEAD")
    (root / "shared.txt").write_text("human staged edit")
    git(root, "add", "shared.txt")
    before = git(root, "diff", "--cached")
    result = await manager.revert_paths("p", ["shared.txt", "new.txt"], base_ref=start, commit=False)
    assert not result["errors"] and result["commit_hash"] is None
    assert (root / "shared.txt").read_text() == "base" and not (root / "new.txt").exists()
    assert git(root, "diff", "--cached") == before and git(root, "rev-parse", "HEAD") == head


@pytest.mark.asyncio
async def test_large_manifest_and_ignored_output(workspace):
    root, manager = workspace
    (root / ".gitignore").write_text("scratch/\n")
    files = {f"Content/level_{i:03d}_{'a'*115}.txt":"data" for i in range(280)}
    files["scratch/temp.txt"] = "local output"
    result = await manager.deliver("p", files, "many assets", author="Agent", policy=GitPolicy("local"))
    assert result["commit_hash"]
    assert len(git(root, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD").splitlines()) == 280
    assert not git(root, "ls-files", "scratch") and (root / "scratch/temp.txt").exists()


@pytest.mark.asyncio
async def test_managed_merge_can_stay_local(workspace):
    root, manager = workspace
    git(root, "switch", "-c", "feat/req")
    (root / "new.txt").write_text("work")
    git(root, "add", "new.txt")
    git(root, "commit", "-m", "work")
    manager.push = AsyncMock(side_effect=AssertionError)
    (root / "user.txt").write_text("held for review")
    git(root, "add", "user.txt")
    rejected = await manager.merge_branch("p", "feat/req", "trunk", push=False)
    assert not rejected["success"] and git(root, "branch", "--show-current") == "feat/req"
    assert git(root, "diff", "--cached", "--name-only") == "user.txt"
    git(root, "restore", "--staged", "--", "user.txt")
    result = await manager.merge_branch("p", "feat/req", "trunk", push=False)
    assert result["success"] and not result["pushed"] and (root / "new.txt").read_text() == "work"
    manager.push.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("workflow", ["local", "manual"])
async def test_no_automatic_checkout_even_with_old_requirement_branch(workspace, monkeypatch, workflow):
    from types import SimpleNamespace
    from orchestration import requirement_pipeline as rp, ticket_pipeline as tp
    root, manager = workspace
    manager._run_git = AsyncMock(side_effect=AssertionError)
    for mod in (rp, tp):
        monkeypatch.setattr(mod, "git_manager", manager)
    db = SimpleNamespace(fetch_one=AsyncMock(return_value={"git_workflow":workflow, "branch_name":"feat/old"}))
    run = SimpleNamespace(orch=None, db=db, project_id="p", requirement_id="r", ticket={"requirement_id":"r"})
    assert await rp.create_feature_branch(run) is rp.CONTINUE
    assert await tp.switch_to_feature_branch(run) is tp.CONTINUE
    manager._run_git.assert_not_called()


@pytest.mark.asyncio
async def test_manual_build_runs_to_completion_without_a_git_repository(tmp_path, monkeypatch):
    import asyncio
    import ci_pipeline as ci
    from database import Database
    store = Database(":memory:")
    await store.connect()
    try:
        await store.init_tables()
        await store.insert("projects", {"id":"p", "name":"Manual", "mode":"manual", "created_at":"now", "updated_at":"now"})
        manager = GitManager()
        manager.set_project_path("p", str(tmp_path))
        manager._run_git = AsyncMock(side_effect=AssertionError)
        monkeypatch.setattr(ci, "git_manager", manager)
        monkeypatch.setattr(ci, "db", store)
        done = asyncio.Event()
        async def event(pid, kind, payload):
            if kind in ("ci_build_completed", "ci_build_failed"):
                done.set()
        monkeypatch.setattr(ci.event_manager, "publish_to_project", event)
        result = await ci.CIPipelineRunner().trigger_build("p", "develop_build", trigger="sop")
        await asyncio.wait_for(done.wait(), 10)
        row = await store.fetch_one("SELECT status,branch FROM ci_builds WHERE id=?", (result["build_id"],))
        assert row == {"status":"success","branch":"workspace"}
        assert not (tmp_path / ".git").exists()
        manager._run_git.assert_not_called()
    finally:
        await store.disconnect()
