"""打回前置工单和已完成的下游工单，提交后按依赖顺序更新看板。"""
from models import TicketStatus
from repositories import ticket_rejection
from repositories.ticket_state import publish_log
from events import event_manager
import logging

logger = logging.getLogger(__name__)


async def reject(store, ticket, reason, requested_source, cascade):
    project_id, ticket_id = ticket["project_id"], ticket["id"]
    old_status = ticket["status"]
    is_human = requested_source == "human" or old_status == TicketStatus.DEPLOYED.value
    source = "human" if is_human else "agent"

    if old_status == TicketStatus.TESTING_IN_PROGRESS.value and not is_human:
        # Agent 测试打回 → fix_issues
        new_status = TicketStatus.TESTING_FAILED.value
        message = f"测试不通过: {reason}"
        agent_name = "TestAgent"
    else:
        # development_done（验收打回）或 deployed（人工复查打回）→ rework 返工链
        new_status = TicketStatus.ACCEPTANCE_REJECTED.value
        message = f"人工复查打回: {reason}" if is_human else f"验收不通过: {reason}"
        agent_name = "ProductAgent"

    logs = await ticket_rejection.reject(
        store, ticket, target=new_status, agent=agent_name, message=message, cascade=cascade,
        downstream_message=f"级联打回（依赖 {ticket_id} 被打回）→ 回到待执行队列，等前置完成后自动开始: {reason}",
    )
    if logs is None:
        return None
    for log in logs:
        await publish_log(project_id, log)
        payload = {"ticket_id": log["ticket_id"], "from": log["from_status"], "to": log["to_status"],
                   "reason": reason, "source": source}
        if log["ticket_id"] != ticket_id:
            payload.update(cascade_of=ticket_id, reason=f"级联打回: {reason}", source="human")
        try:
            await event_manager.publish_to_project(project_id, "ticket_rejected", payload)
        except Exception:
            logger.warning("工单 %s 已打回，推送失败", log["ticket_id"], exc_info=True)
    return {"message": message, "new_status": new_status, "source": source,
            "cascaded": [log["ticket_id"] for log in logs[1:]]}
