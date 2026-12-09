"""用户确认或打回视频后处理当前卡片、归档及重新派单。"""
import asyncio
import json
import logging

from events import event_manager
from repositories import projects, tickets, video_gate
from repositories.ticket_state import commit_transition
from runtime_facade import get_orchestrator
from services.ticket_gate import load_ticket_pending_gate
from services.trial_review import can_finish
from sop import loader
from work_package import archive_paths, checked_package_dir

logger = logging.getLogger(__name__)


def _files(repo, gate, tid, reject):
    slug = str(gate.get("work_slug") or "")
    work = checked_package_dir(repo, slug) if repo else None
    if work is None:
        return []
    marker = work / ".ads-waiting-human.json"
    if marker.is_file():
        if marker.is_symlink():
            return []
        payload = json.loads(marker.read_text(encoding="utf8"))
        if not isinstance(payload, dict) or payload.get("ticket_id") != tid:
            return []
        if payload.get("_message_id") and payload["_message_id"] != gate.get("_message_id"):
            return []
    archived = archive_paths(repo, slug, gate.get("preview_paths") or []) if reject else []
    marker.unlink(missing_ok=True)
    return archived


async def _state(pid, tid, old, new):
    try:
        await event_manager.publish_to_project(pid, "ticket_status_changed", {
            "ticket_id": tid, "from": old, "to": new, "agent": "Operator"})
    except Exception:
        logger.warning("推送人审决定失败: %s", tid, exc_info=True)


async def _retry(store, ticket, prefix, gate_status, reason):
    pid, tid = ticket["project_id"], ticket["id"]
    try:
        row = await projects.find_trait_column(store, pid)
        traits = projects.trait_array((row or {}).get("traits"))
        stages = loader.compose_sop(traits=traits, ticket_type=ticket.get("type") or "feature").get("stages") or []
        trigger = next((s.get("trigger_on") for s in stages if s.get("id") == prefix), None)
    except Exception:
        logger.warning("读取打回阶段的重跑位置失败: %s", tid, exc_info=True)
        trigger = None
    if not trigger or trigger == gate_status:
        return gate_status
    log = await commit_transition(store, project_id=pid, ticket_id=tid, expected=gate_status, target=trigger,
                                  expected_run=ticket.get("active_run_id"), agent="Operator", action="video_gate_retry",
                                  detail={"reason": reason})
    if log:
        await _state(pid, tid, gate_status, trigger)
        return trigger
    return None


async def resolve(store, ticket, action, reason, submitted_id, recovery_note=""):
    pid, tid, old = ticket["project_id"], ticket["id"], ticket["status"]
    prefix = old.removesuffix("_ready")
    reject = action == "reject"
    target = prefix + ("_rejected" if reject else "_done")
    gate = await load_ticket_pending_gate(store, pid, tid, ticket) or {}
    mid = str(gate.get("_message_id") or "")
    if submitted_id and submitted_id != mid:
        return None
    reuse = gate.get("reuse_source")
    evidence = {}
    if reuse:
        if not mid or submitted_id != mid or old != "director_clip_trial_ready":
            return None
        from services.trial_reuse import decision_evidence
        if action == "confirm":
            evidence = await decision_evidence(store, pid, tid, gate, recovery_note)
        elif reject:
            # 用户拒绝复用不等于授权再次生成，更不能归档或删除旧单原件。
            target = "blocked"
    finish_trial = action == "finish_trial"
    if finish_trial:
        if not submitted_id or not await can_finish(store, ticket, gate):
            return None
        target = "testing_done"
    if not await video_gate.decide(store, ticket, mid, action, target, reason, **({"evidence":evidence} if evidence else {})):
        return None
    archived = []
    try:
        repo = await projects.get_repo_path(store, pid)
        archived = await asyncio.to_thread(_files, repo, gate, tid, reject and not reuse)
    except (OSError, ValueError, RuntimeError):
        logger.warning("已保存人审决定，处理预览文件失败: %s", tid, exc_info=True)
    if reject:
        try:
            await get_orchestrator()._write_phase_comment(pid, tid, "Operator", f"人审打回 {prefix}：{reason}", phase=target)
        except Exception:
            logger.warning("已保存人审决定，写阶段评论失败: %s", tid, exc_info=True)
    await _state(pid, tid, old, target)
    if reject and reuse:
        return {"ok":True, "ticket_id":tid, "from":old, "to":target, "gate_status":target, "archived":[]}
    dispatch = await _retry(store, ticket, prefix, target, reason) if reject else target
    if dispatch and not finish_trial:
        try:
            asyncio.create_task(get_orchestrator().process_ticket(pid, tid))
        except Exception:
            logger.warning("人审后触发调度失败: %s", tid, exc_info=True)
    latest = dispatch
    if latest is None:
        row = await tickets.get_for_project(store, ticket_id=tid, project_id=pid)
        latest = (row or {}).get("status")
    return {"ok": True, "ticket_id": tid, "from": old, "to": latest, "gate_status": target,
            "reason": reason, "archived": archived}
