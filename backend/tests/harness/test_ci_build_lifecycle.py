"""真实构建行、离线动作和伪 Git：核对跨项目、终态竞争和日志归属。"""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio
from fastapi import HTTPException

import ci_pipeline as web
from api import ci as api
from ci.strategies import ue
from database import Database
from repositories import build_logs


@pytest_asyncio.fixture
async def env(monkeypatch, tmp_path):
    store = Database(":memory:")
    await store.connect()
    try:
        await store.init_tables()
        for pid in ("p", "other"):
            await store.insert("projects", dict(id=pid, name=pid, created_at="now", updated_at="now"))
        await store.insert("ci_builds", dict(id="ci-a", project_id="p", build_type="ubt_compile",
                           branch="main", status="pending", created_at="now"))
        events = AsyncMock()
        strategy = ue.UECIStrategy()
        for mod in (ue, web):
            monkeypatch.setattr(mod, "db", store)
            monkeypatch.setattr(mod, "event_manager", SimpleNamespace(publish_to_project=events))
        for name in ("_create_ci_compile_bug", "_save_screenshot_to_chat", "_proactive_diagnose"):
            monkeypatch.setattr(strategy, name, AsyncMock())
        monkeypatch.setattr(ue, "require_action", Mock(side_effect=AssertionError("禁止启动真实引擎")))
        monkeypatch.setattr(build_logs, "LOG_ROOT", tmp_path)
        yield store, strategy, events
    finally:
        await store.disconnect()


async def row(store):
    return await store.fetch_one("SELECT * FROM ci_builds WHERE id='ci-a'")


@pytest.mark.asyncio
async def test_cancel_is_project_scoped_and_blocks_queued_workers(env, monkeypatch):
    store, strategy, events = env
    with pytest.raises(HTTPException):
        await api.cancel_build("other", "ci-a")
    assert (await row(store))["status"] == "pending"
    await api.cancel_build("p", "ci-a")
    results = await asyncio.gather(api.cancel_build("p", "ci-a"), api.cancel_build("p", "ci-a"), return_exceptions=True)
    assert all(isinstance(r, HTTPException) for r in results)
    runner = web.CIPipelineRunner()
    action = AsyncMock()
    monkeypatch.setattr(runner, "_run_develop_build", action)
    await runner._execute_build("ci-a", "p", "develop_build")
    await strategy._run_build("ci-a", "p", "ubt_compile", {})
    assert not action.await_count and not ue.require_action.call_count
    assert [c.args[2]["status"] for c in events.await_args_list] == ["cancelled"]


@pytest.mark.asyncio
@pytest.mark.parametrize("late", ["success", "error", "raise"])
async def test_cancel_during_ue_action_wins_against_every_outcome(env, monkeypatch, tmp_path, late):
    store, strategy, events = env

    async def run(params):
        await api.cancel_build("p", "ci-a")
        await params["log_callback"]("warning: late output")
        if late == "raise":
            raise OSError("fake")
        return SimpleNamespace(data={"status": late, "errors":["problem"], "screenshots":["late.png"]})

    monkeypatch.setattr(ue, "require_action", lambda key: SimpleNamespace(run=run))
    await strategy._run_build("ci-a", "p", "take_screenshot", {})
    saved = await row(store)
    assert saved["status"] == "cancelled" and not saved["raw_output_tail"]
    assert [c.args[1] for c in events.await_args_list] == ["ci_build_completed"]
    assert not list(tmp_path.glob("*.log"))
    strategy._save_screenshot_to_chat.assert_not_awaited()
    strategy._proactive_diagnose.assert_not_awaited()


@pytest.mark.asyncio
async def test_ue_preserves_full_log_and_status_if_event_channel_is_down(env, monkeypatch):
    store, strategy, events = env
    messages = ["begin", "middle", "warning: last"]
    events.side_effect = OSError("offline")

    async def run(params):
        assert params["project_id"] == "p"
        assert params["platform"] == "Win64"
        for line in messages:
            await params["log_callback"](line)
        return SimpleNamespace(data={"status": "success", "raw_head":"begin", "raw_tail":"warning: last"})

    monkeypatch.setattr(ue, "require_action", lambda key: SimpleNamespace(run=run))
    await strategy._run_build("ci-a", "p", "package_client", {"project_id":"other", "log_callback":None})
    saved = await row(store)
    assert saved["status"] == "success"
    assert json.loads(saved["build_log"]) == [{"step":"package_client", "passed":True}]
    assert build_logs.read("ci-a", saved["log_file_path"]).splitlines() == messages
    assert [c.args[2] for c in events.await_args_list if c.args[1] == "ue_package_log"] == [
        {"build_id":"ci-a", "line":line} for line in messages
    ]
    strategy._proactive_diagnose.assert_not_awaited()


@pytest.mark.asyncio
async def test_failed_ue_build_keeps_error_evidence_and_notifies_once(env, monkeypatch):
    store, strategy, events = env
    result = SimpleNamespace(data={"status":"error", "errors":["plain diagnostic"]})
    monkeypatch.setattr(ue, "require_action", lambda key: SimpleNamespace(run=AsyncMock(return_value=result)))
    await strategy._run_build("ci-a", "p", "ubt_compile", {})
    await strategy._run_build("ci-a", "p", "ubt_compile", {})
    saved = await row(store)
    assert (saved["status"], saved["error_message"]) == ("failed", "plain diagnostic")
    strategy._proactive_diagnose.assert_awaited_once()
    strategy._create_ci_compile_bug.assert_awaited_once()
    assert len(events.await_args_list) == 1


@pytest.mark.asyncio
async def test_cancel_during_web_tests_does_not_merge_or_publish_success(env, monkeypatch):
    store, _, events = env
    runner = web.CIPipelineRunner()
    git = SimpleNamespace(get_current_branch=AsyncMock(return_value="feat/original"),
                          get_primary_branch=AsyncMock(return_value="main"), switch_branch=AsyncMock(return_value=True),
                          _repo_path=lambda _: "fixture", merge_branch=AsyncMock(), ensure_branch=AsyncMock())
    monkeypatch.setattr(web, "git_manager", git)
    monkeypatch.setattr(runner, "_get_branch_head", AsyncMock(return_value="abc"))
    for name in ("_check_syntax", "_smoke_test"):
        monkeypatch.setattr(runner, name, AsyncMock(return_value=(True, "passed")))

    async def cancel_before_merge(path):
        await api.cancel_build("p", "ci-a")
        return True, "passed"

    monkeypatch.setattr(runner, "_run_tests", cancel_before_merge)
    await runner._execute_build("ci-a", "p", "develop_build")
    assert (await row(store))["status"] == "cancelled"
    git.merge_branch.assert_not_called()
    git.switch_branch.assert_any_await("p", "feat/original")
    assert [c.args[2]["status"] for c in events.await_args_list] == ["cancelled"]
