"""恢复成功后才清除停止标记并请求重新派单。"""
import asyncio
import logging
from functools import partial
from pathlib import Path

import llm_client
from events import event_manager
from image_block_markers import clear_image_blocked_markers
from repositories import projects, tickets
from repositories.ticket_state import commit_transition
from runtime_facade import get_orchestrator
from services.operator_transitions import announce_operation

logger = logging.getLogger(__name__)


def _clear_markers(repo):
    root = Path(repo)
    return clear_image_blocked_markers(root / "works") + clear_image_blocked_markers(root)


async def restore(store, ticket, target):
    pid, tid = ticket["project_id"], ticket["id"]
    message = f"已取消工单恢复 → {target}"
    log = await commit_transition(
        store, project_id=pid, ticket_id=tid, expected="cancelled", expected_run=ticket.get("active_run_id"),
        target=target, agent="Operator", action="restore_cancelled", detail={"message": message},
        write_related=partial(tickets.clear_action, ticket_id=tid),
    )
    if log is None:
        return None
    try:
        llm_client.clear_ticket_cli_abort(tid)
    except Exception:
        logger.warning("恢复工单 %s 后清理 CLI 标记失败", tid, exc_info=True)
    count = 0
    try:
        repo = await projects.get_repo_path(store, pid)
        if repo:
            count = await asyncio.to_thread(_clear_markers, repo)
    except Exception:
        logger.warning("恢复工单 %s 后清理生图标记失败", tid, exc_info=True)
    await announce_operation(store, pid, log, message + f"（清掉 {count} 个生图阻塞标记）" if count else None)
    try:
        await event_manager.publish_to_project(pid, "ticket_status_changed", {
            "ticket_id": tid, "from": "cancelled", "to": target, "agent": "Operator",
        })
    except Exception:
        logger.warning("推送工单 %s 恢复事件失败", tid, exc_info=True)
    try:
        await get_orchestrator()._publish_ticket_ready(pid, tid)
    except Exception:
        logger.warning("恢复工单 %s 后派单失败，将由轮询重试", tid, exc_info=True)
    return count
