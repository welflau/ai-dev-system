"""手动修改工单时，时间戳和审计记录与状态一起提交；保留看板原有的通知格式。"""
import json
import logging
from functools import partial

from models import STATUS_LABELS
from repositories import ticket_logs, tickets
from repositories.ticket_state import commit_transition, publish_log, transition

logger = logging.getLogger(__name__)


async def change_status(store, ticket, target):
    old, tid = ticket["status"], ticket["id"]
    label = STATUS_LABELS.get(target, target)
    related = None
    if target == "deployed":
        related = partial(tickets.record_completion, ticket_id=tid)
    elif target in {"architecture_in_progress", "development_in_progress", "testing_in_progress", "deploying"}:
        related = partial(tickets.record_first_start, ticket_id=tid)
    return await transition(
        store, project_id=ticket["project_id"], ticket_id=tid, expected=old, target=target,
        agent=None, action="update_status",
        detail={"message": f"手动变更状态: {STATUS_LABELS.get(old, old)} → {label}"},
        write_related=related, publish_log=True,
        event_payload={"ticket_id": tid, "from_status": old, "to_status": target, "status_label": label},
    )


async def unblock(store, ticket, target, message):
    return await transition(
        store, project_id=ticket["project_id"], ticket_id=ticket["id"], expected="blocked", target=target,
        agent="Operator", action="unblock", detail={"message": message},
        publish_log=True, event_name="ticket_unblocked",
    )

async def begin_cancel(store, ticket, message):
    tid = ticket["id"]
    return await commit_transition(
        store, project_id=ticket["project_id"], ticket_id=tid, expected=ticket["status"], target="cancelled",
        expected_run=ticket.get("active_run_id"), agent=None, action="cancelled", detail={"message": message},
        write_related=partial(tickets.clear_action, ticket_id=tid),
    )


async def announce_operation(store, project_id, log, final_message=None):
    # 文件操作的结果仅在事务外可知；保留原日志 ID 和提交时间。
    if final_message is not None:
        detail = json.dumps({"message": final_message}, ensure_ascii=False)
        try:
            if await ticket_logs.update_operation_detail(store, log["id"], project_id, log["ticket_id"], log["action"], detail):
                log = {**log, "detail": detail}
        except Exception:
            logger.warning("工单状态已提交，补写文件操作摘要失败: %s", log["id"], exc_info=True)
    await publish_log(project_id, log)
