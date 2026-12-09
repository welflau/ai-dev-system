"""手动改状态和解除阻塞：审计与状态同进退，过期的操作者不能覆盖新状态。"""
import sqlite3
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import HTTPException

from api import tickets
from database import Database
from orchestrator import orchestrator


@pytest_asyncio.fixture
async def workspace(monkeypatch):
    store = Database(":memory:")
    await store.connect()
    try:
        await store.init_tables()
        dates = dict(created_at="2026-11-27", updated_at="2026-11-27")
        await store.insert("projects", dict(id="p", name="项目", **dates))
        await store.insert("requirements", dict(id="r", project_id="p", title="需求", description="", **dates))
        await store.insert("tickets", dict(id="t", project_id="p", requirement_id="r", title="工单", **dates))
        monkeypatch.setattr(tickets, "db", store)
        monkeypatch.setattr(orchestrator, "transition_rules", {})
        monkeypatch.setattr(orchestrator, "_reject_count_since_reset", AsyncMock(return_value=3))
        monkeypatch.setattr(orchestrator, "_publish_ticket_ready", AsyncMock())
        publish = AsyncMock()
        monkeypatch.setattr(tickets.event_manager, "publish_to_project", publish)
        yield store, publish
    finally:
        await store.disconnect()


@pytest.mark.asyncio
async def test_block_active_ticket_stops_its_runtime_after_transition(workspace, monkeypatch):
    store, _ = workspace
    await store.execute("UPDATE tickets SET status='director_batch_gen_in_progress' WHERE id='t'")
    abort = AsyncMock(return_value=1)
    monkeypatch.setattr(tickets, "_abort_ticket_runtime", abort)
    result = await tickets.update_ticket_status("p", "t", {"status": "blocked"})
    assert result["to_status"] == "blocked"
    abort.assert_awaited_once_with("t")


@pytest.mark.asyncio
async def test_manual_status_log_and_browser_events(workspace):
    store, publish = workspace
    response = await tickets.update_ticket_status("p", "t", {"status": "architecture_in_progress"})
    row = await store.fetch_one("SELECT * FROM tickets WHERE id='t'")
    assert row["status"] == response["to_status"] == "architecture_in_progress"
    assert row["started_at"]
    log, = await store.fetch_all("SELECT * FROM ticket_logs")
    (project, event, payload), (_, changed, state) = [c.args for c in publish.await_args_list]
    assert (project, event, changed) == ("p", "log_added", "ticket_status_changed")
    assert payload["id"] == log["id"] and payload["requirement_id"] == "r"
    assert (state["from_status"], state["to_status"]) == ("pending", row["status"])
    assert await tickets.update_ticket_status("p", "t", {"status": row["status"]}) == {
        "message": "状态未变", "status": row["status"]}
    assert publish.await_count == 2


@pytest.mark.asyncio
async def test_failed_audit_does_not_start_ticket(workspace):
    store, publish = workspace
    await store.execute("CREATE TRIGGER fail_audit BEFORE INSERT ON ticket_logs "
                        "BEGIN SELECT RAISE(ABORT, 'no log'); END")
    with pytest.raises(sqlite3.IntegrityError, match="no log"):
        await tickets.update_ticket_status("p", "t", {"status": "architecture_in_progress"})
    assert await store.fetch_one("SELECT status, started_at FROM tickets WHERE id='t'") == {
        "status": "pending", "started_at": None}
    publish.assert_not_awaited()


@pytest.mark.asyncio
async def test_late_unblock_cannot_revive_cancelled_ticket(workspace, monkeypatch):
    store, publish = workspace
    await store.update("tickets", {"status": "blocked"}, "id=?", ("t",))

    async def concurrent_cancel(*args):
        await store.update("tickets", {"status": "cancelled"}, "id=?", ("t",))
        return []

    monkeypatch.setattr(tickets, "_ticket_sop_stages", concurrent_cancel)
    with pytest.raises(HTTPException) as err:
        await tickets.unblock_ticket("p", "t", "pending")
    assert err.value.status_code == 409
    assert (await store.fetch_one("SELECT status FROM tickets WHERE id='t'"))["status"] == "cancelled"
    assert not await store.fetch_all("SELECT * FROM ticket_logs")
    publish.assert_not_awaited()
    orchestrator._publish_ticket_ready.assert_not_awaited()


@pytest.mark.asyncio
async def test_unblock_keeps_reset_marker_and_dispatch(workspace, monkeypatch):
    store, publish = workspace
    await store.update("tickets", {"status": "blocked"}, "id=?", ("t",))
    monkeypatch.setattr(tickets, "_ticket_sop_stages", AsyncMock(return_value=[]))
    response = await tickets.unblock_ticket("p", "t")
    assert (response["new_status"], response["reject_count_cleared"]) == ("pending", 3)
    log, = await store.fetch_all("SELECT * FROM ticket_logs")
    assert (log["action"], log["from_status"], log["to_status"]) == ("unblock", "blocked", "pending")
    assert publish.await_args_list[-1].args == ("p", "ticket_unblocked", {
        "ticket_id": "t", "from": "blocked", "to": "pending"})
    orchestrator._publish_ticket_ready.assert_awaited_once_with("p", "t")


@pytest.mark.asyncio
@pytest.mark.parametrize("batch", [False, True])
async def test_cancel_audit_failure_keeps_ticket_running(workspace, monkeypatch, batch):
    store, publish = workspace
    abort = AsyncMock()
    monkeypatch.setattr(tickets, "_abort_ticket_runtime", abort)
    await store.execute("CREATE TRIGGER fail_audit BEFORE INSERT ON ticket_logs "
                        "BEGIN SELECT RAISE(ABORT, 'no log'); END")
    if batch:
        assert (await tickets.cancel_active_tickets("p"))["cancelled"] == 0
    else:
        with pytest.raises(sqlite3.IntegrityError, match="no log"):
            await tickets.cancel_ticket("p", "t")
    assert (await store.fetch_one("SELECT status FROM tickets WHERE id='t'"))["status"] == "pending"
    abort.assert_not_awaited()
    publish.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("new_status,new_run", [("deployed", None), ("pending", "new")])
async def test_batch_stop_skips_completed_or_reassigned_since_list(workspace, monkeypatch, new_status, new_run):
    store, publish = workspace
    cancel_one = tickets._cancel_ticket_status_only
    abort = AsyncMock()
    monkeypatch.setattr(tickets, "_abort_ticket_runtime", abort)

    async def raced(row, **kw):
        await store.update("tickets", {"status": new_status, "active_run_id": new_run}, "id=?", ("t",))
        return await cancel_one(row, **kw)

    monkeypatch.setattr(tickets, "_cancel_ticket_status_only", raced)
    assert (await tickets.cancel_active_tickets("p"))["cancelled"] == 0
    assert await store.fetch_one("SELECT status, active_run_id FROM tickets WHERE id='t'") == {
        "status": new_status, "active_run_id": new_run}
    assert not await store.fetch_all("SELECT * FROM ticket_logs")
    abort.assert_not_awaited()
    publish.assert_not_awaited()


@pytest.mark.asyncio
async def test_cancel_stops_after_commit_then_notifies_in_order(workspace, monkeypatch):
    store, publish = workspace
    await store.update("tickets", {"current_action": "build", "current_action_latest_log": "active"}, "id=?", ("t",))
    async def abort(tid):
        assert await store.fetch_one("SELECT status,current_action,current_action_latest_log FROM tickets WHERE id=?", (tid,)) == {
            "status": "cancelled", "current_action": None, "current_action_latest_log": None}
        assert await store.fetch_one("SELECT action FROM ticket_logs") == {"action": "cancelled"}
        publish.assert_not_awaited()
    monkeypatch.setattr(tickets, "_abort_ticket_runtime", abort)
    assert await tickets.cancel_ticket("p", "t") == {"message": "工单已取消", "reverted": False, "revert": None}
    assert [c.args[1] for c in publish.await_args_list] == ["log_added", "ticket_status_changed"]


@pytest.mark.asyncio
async def test_cancel_with_revert_reports_file_result_separately(workspace, monkeypatch):
    store, publish = workspace
    abort = AsyncMock()
    monkeypatch.setattr(tickets, "_abort_ticket_runtime", abort)

    async def revert(*_args):
        abort.assert_awaited_once_with("t")
        assert await store.fetch_one("SELECT action FROM ticket_logs") == {"action": "cancelled"}
        publish.assert_not_awaited()
        return {"strategy": "git", "restored": ["docs/demo.md"]}

    monkeypatch.setattr(tickets, "_revert_ticket_changes", revert)
    result = await tickets.cancel_ticket("p", "t", revert=True)
    assert result["message"] == "工单已取消并回滚（git，1 项）"
    assert result["reverted"] and result["revert"]["restored"] == ["docs/demo.md"]
    logs = await store.fetch_all("SELECT id, action, detail FROM ticket_logs ORDER BY rowid")
    assert [row["action"] for row in logs] == ["cancelled", "revert"]
    assert result["message"] in logs[0]["detail"]
    assert [c.args[1] for c in publish.await_args_list] == ["log_added", "ticket_status_changed", "log_added"]
    assert publish.await_args_list[0].args[2]["detail"] == logs[0]["detail"]


@pytest.mark.asyncio
async def test_batch_stop_matches_literal_stage_suffix(workspace, monkeypatch):
    store, publish = workspace
    abort = AsyncMock()
    monkeypatch.setattr(tickets, "_abort_ticket_runtime", abort)
    await store.update("tickets", {"status": "humanXinYprogress"}, "id=?", ("t",))
    assert (await tickets.cancel_active_tickets("p"))["cancelled"] == 0
    abort.assert_not_awaited()
    await store.update("tickets", {"status": "review_in_progress"}, "id=?", ("t",))
    assert (await tickets.cancel_active_tickets("p"))["cancelled"] == 1
    abort.assert_awaited_once_with("t")


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["audit", "stale", None])
async def test_restore_cleans_markers_and_dispatches_only_after_commit(workspace, monkeypatch, tmp_path, failure):
    from unittest.mock import Mock
    import llm_client
    store, publish = workspace
    marker = tmp_path / "works" / "output" / ".ads-image-blocked.json"
    marker.parent.mkdir(parents=True)
    marker.write_text("{}", encoding="utf8")
    await store.update("projects", {"git_repo_path": str(tmp_path)}, "id=?", ("p",))
    await store.update("tickets", {"status": "cancelled"}, "id=?", ("t",))
    clear = Mock()
    monkeypatch.setattr(llm_client, "clear_ticket_cli_abort", clear)
    async def stages(*_):
        if failure == "stale":
            await store.update("tickets", {"status": "deployed"}, "id=?", ("t",))
        return []
    monkeypatch.setattr(tickets, "_ticket_sop_stages", stages)
    if failure == "audit":
        await store.execute("CREATE TRIGGER fail_audit BEFORE INSERT ON ticket_logs BEGIN SELECT RAISE(ABORT,'no log'); END")
    if failure:
        with pytest.raises(sqlite3.IntegrityError if failure == "audit" else HTTPException) as error:
            await tickets.restore_cancelled_ticket("p", "t")
        if failure == "stale":
            assert error.value.status_code == 409
        assert marker.exists()
        assert await store.fetch_one("SELECT status FROM tickets") == {"status": "deployed" if failure == "stale" else "cancelled"}
        clear.assert_not_called()
        publish.assert_not_awaited()
        orchestrator._publish_ticket_ready.assert_not_awaited()
    else:
        result = await tickets.restore_cancelled_ticket("p", "t")
        assert (result["new_status"], result["cleared_image_blocked"]) == ("pending", 1)
        assert not marker.exists()
        clear.assert_called_once_with("t")
        row = await store.fetch_one("SELECT action, detail FROM ticket_logs")
        assert row["action"] == "restore_cancelled" and "1 个生图阻塞标记" in row["detail"]
        assert [c.args[1] for c in publish.await_args_list] == ["log_added", "ticket_status_changed"]
        orchestrator._publish_ticket_ready.assert_awaited_once_with("p", "t")


@pytest.mark.asyncio
@pytest.mark.parametrize("fail", [False, True])
async def test_cascade_reject_uses_child_requirement_and_rolls_back_whole_decision(workspace, fail):
    from models import TicketRejectRequest
    store, publish = workspace
    dates = dict(created_at="now", updated_at="now")
    await store.update("tickets", {"status": "deployed"}, "id=?", ("t",))
    await store.insert("requirements", dict(id="second", project_id="p", title="other", description="", **dates))
    for tid, dep in (("child", "t"), ("leaf", "child")):
        await store.insert("tickets", dict(id=tid, project_id="p", requirement_id="second", title=tid, status="deployed",
                           assigned_agent="Dev", dependencies=f'["{dep}"]', **dates))
    req = TicketRejectRequest(reason="redo", source="human")
    if fail:
        await store.execute("CREATE TRIGGER fail_leaf BEFORE INSERT ON ticket_logs WHEN NEW.ticket_id='leaf' "
                            "BEGIN SELECT RAISE(ABORT,'last audit'); END")
        with pytest.raises(sqlite3.IntegrityError, match="last audit"):
            await tickets.reject_ticket("p", "t", req)
        assert not await store.fetch_all("SELECT id FROM tickets WHERE status!='deployed'")
        assert not await store.fetch_all("SELECT id FROM ticket_logs")
        publish.assert_not_awaited()
    else:
        result = await tickets.reject_ticket("p", "t", req)
        assert (result["new_status"], result["cascaded"]) == ("acceptance_rejected", ["child","leaf"])
        rows = await store.fetch_all("SELECT ticket_id, requirement_id FROM ticket_logs ORDER BY rowid")
        assert [(r["ticket_id"], r["requirement_id"]) for r in rows] == [("t","r"),("child","second"),("leaf","second")]
        assert not await store.fetch_all("SELECT id FROM tickets WHERE status='pending' AND assigned_agent IS NOT NULL")
        assert [c.args[1] for c in publish.await_args_list] == ["log_added","ticket_rejected"] * 3


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["confirm", "other_card", "write_failure", "reject"])
async def test_video_decision_consumes_only_current_card_after_commit(workspace, tmp_path, monkeypatch, scenario):
    import asyncio
    import json
    import sop.loader
    store, publish = workspace
    mid = "card-1"
    work = tmp_path / "works" / "sample"
    work.mkdir(parents=True)
    marker = work / ".ads-waiting-human.json"
    payload = {"ticket_id": "t", "work_slug": "sample", "preview_paths": ["works/sample/image.png"],
               "_message_id": mid, "waiting_human": True}
    marker.write_text(json.dumps(payload), encoding="utf8")
    preview = work / "image.png"
    preview.write_bytes(b"local fixture")
    await store.update("projects", {"git_repo_path": str(tmp_path)}, "id=?", ("p",))
    await store.update("tickets", {"status": "director_visual_ready"}, "id=?", ("t",))
    for key, tid in ((mid, "t"), ("card-2", "other")):
        await store.insert("chat_messages", dict(id=key, project_id="p", role="assistant", content="preview", created_at="now",
                           action_type="confirm_video_gate", action_state="pending", action_data=json.dumps({**payload, "ticket_id": tid})))
    monkeypatch.setattr(orchestrator, "process_ticket", AsyncMock())
    monkeypatch.setattr(orchestrator, "_write_phase_comment", AsyncMock())
    monkeypatch.setattr(sop.loader, "compose_sop", lambda **_: {"stages":[{"id":"director_visual","trigger_on":"script_done"}]})
    action = "reject" if scenario in ("reject","write_failure") else "confirm"
    body = {"action":action, "reason":"重做", "work_slug":"sample", "preview_paths":payload["preview_paths"],
            "message_id":"card-2" if scenario == "other_card" else mid}
    if scenario in ("write_failure","other_card"):
        if scenario == "write_failure":
            await store.execute("CREATE TRIGGER no_card BEFORE UPDATE ON chat_messages BEGIN SELECT RAISE(ABORT,'no card'); END")
        with pytest.raises(sqlite3.IntegrityError if scenario == "write_failure" else HTTPException) as exc:
            await tickets.resolve_director_video_gate("t", body)
        if scenario == "other_card":
            assert exc.value.status_code == 409
        assert (await store.fetch_one("SELECT status FROM tickets"))["status"] == "director_visual_ready"
        assert marker.exists() and preview.exists()
        assert not await store.fetch_all("SELECT id FROM chat_messages WHERE action_state!='pending'")
        assert not await store.fetch_all("SELECT id FROM ticket_logs")
        orchestrator._write_phase_comment.assert_not_awaited()
        publish.assert_not_awaited()
        await asyncio.sleep(0)
        orchestrator.process_ticket.assert_not_awaited()
    else:
        result = await tickets.resolve_director_video_gate("t", body)
        assert result["to"] == ("director_visual_done" if action == "confirm" else "script_done")
        assert (await store.fetch_one("SELECT status FROM tickets"))["status"] == result["to"]
        assert not marker.exists() and preview.exists() == (action == "confirm")
        assert (await store.fetch_one("SELECT action_state FROM chat_messages WHERE id=?", (mid,)))["action_state"] == (
            "executed" if action == "confirm" else "cancelled")
        assert (await store.fetch_one("SELECT action_state FROM chat_messages WHERE id='card-2'"))["action_state"] == "pending"
        assert (await store.fetch_one("SELECT COUNT(*) AS n FROM ticket_logs"))["n"] >= 1
        await asyncio.sleep(0)
        orchestrator.process_ticket.assert_awaited_once_with("p","t")


@pytest.mark.asyncio
async def test_video_reject_does_not_restart_ticket_cancelled_after_decision(workspace, monkeypatch):
    import asyncio
    import sop.loader
    store, publish = workspace
    await store.update("tickets", {"status":"director_visual_ready"}, "id=?", ("t",))
    async def cancel_on_event(_pid, kind, data):
        if kind == "ticket_status_changed" and data["to"] == "director_visual_rejected":
            await store.update("tickets", {"status":"cancelled"}, "id=?", ("t",))
    publish.side_effect = cancel_on_event
    monkeypatch.setattr(orchestrator, "process_ticket", AsyncMock())
    monkeypatch.setattr(orchestrator, "_write_phase_comment", AsyncMock())
    monkeypatch.setattr(sop.loader, "compose_sop", lambda **_: {"stages":[{"id":"director_visual","trigger_on":"script_done"}]})
    result = await tickets.resolve_director_video_gate("t", {"action":"reject","reason":"重做"})
    assert result["gate_status"] == "director_visual_rejected" and result["to"] == "cancelled"
    assert (await store.fetch_one("SELECT status FROM tickets"))["status"] == "cancelled"
    await asyncio.sleep(0)
    orchestrator.process_ticket.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["moved","claimed","audit","ok"])
async def test_direct_ticket_planning_hook_only_dispatches_its_own_transition(workspace, monkeypatch, scenario):
    import database
    store, publish = workspace
    monkeypatch.setattr(database, "db", store)
    monkeypatch.setattr(orchestrator, "process_ticket", AsyncMock())
    if scenario == "moved":
        await store.update("tickets", {"status":"cancelled"}, "id=?", ("t",))
    if scenario == "claimed":
        await store.update("tickets", {"active_run_id":"other"}, "id=?", ("t",))
    if scenario == "audit":
        await store.execute("CREATE TRIGGER deny_log BEFORE INSERT ON ticket_logs BEGIN SELECT RAISE(ABORT,'no audit'); END")
    await tickets._post_create_layer_hooks("p","t","标题","描述","pending")
    row = await store.fetch_one("SELECT status FROM tickets WHERE id='t'")
    if scenario == "ok":
        assert row["status"] == "planning_in_progress"
        assert await store.fetch_one("SELECT from_status,to_status FROM ticket_logs") == {
            "from_status":"pending","to_status":"planning_in_progress"}
        orchestrator.process_ticket.assert_awaited_once_with("p","t")
    else:
        assert row["status"] == ("cancelled" if scenario == "moved" else "pending")
        assert not await store.fetch_all("SELECT id FROM ticket_logs")
        orchestrator.process_ticket.assert_not_awaited()
