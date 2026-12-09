"""需求级操作：同一事务调整需求及其工单，只在提交后发布原有的通知。"""
import json
import logging

from events import event_manager
from repositories import requirements
from repositories.ticket_state import change_in_transaction
from utils import generate_id, now_iso

logger = logging.getLogger(__name__)
_LIVE_TICKETS = "status NOT IN ('deployed','cancelled','trashed')"


class RequirementNotFound(ValueError):
    pass


class TerminalRequirement(ValueError):
    pass


async def open_named(store, project_id, title):
    return await store.fetch_one(
        "SELECT * FROM requirements WHERE project_id=? AND title LIKE ? AND status NOT IN ('completed','cancelled')",
        (project_id, f"%{title}%"))


async def pending_count(store, project_id, req_id):
    row = await store.fetch_one(f"SELECT COUNT(*) AS n FROM tickets WHERE requirement_id=? AND project_id=? AND {_LIVE_TICKETS}",
                                (req_id, project_id))
    return row["n"]


async def close_card(store, project_id, requirement_id, reason=None):
    """只读取项目内需求及工单数量；用户确认时再重新核验并写入。"""
    key = (requirement_id or "").strip()
    if not key:
        return {"type": "error", "message": "需求 ID 不能为空"}
    req = await requirements.get_for_project(store, requirement_id=key, project_id=project_id)
    if not req:
        req = await open_named(store, project_id, key)
    if not req:
        return {"type": "error", "message": f"未找到需求「{key}」"}
    if req["status"] in ("completed", "cancelled"):
        label = "已完成" if req["status"] == "completed" else "已取消"
        return {"type": "error", "message": f"需求已处于终态「{label}」，无需操作"}
    title = req["title"]
    count = await pending_count(store, project_id, req["id"])
    return {"type": "confirm_close_requirement", "requirement_id": req["id"], "title": title,
            "reason": (reason or "用户通过聊天助手关闭").strip(), "pending_tickets": count,
            "message": f"确认关闭需求「{title}」？这将取消 {count} 个未完成工单。"}


async def _update_children(conn, project_id, req_id, timestamp, *, rerun):
    where = "requirement_id=? AND project_id=? AND status!='trashed'"
    if not rerun:
        where += " AND " + _LIVE_TICKETS
    async with conn.execute(f"SELECT id, status FROM tickets WHERE {where}", (req_id, project_id)) as cur:
        tickets = await cur.fetchall()
    for row in tickets:
        if not await change_in_transaction(conn, project_id=project_id, ticket_id=row["id"], expected=row["status"],
                                           target="pending" if rerun else "cancelled", timestamp=timestamp):
            raise RuntimeError("需求内工单未能更新")
    if rerun:
        await conn.execute("UPDATE tickets SET assigned_agent=NULL, result=NULL, completed_at=NULL, active_run_id=NULL "
                           "WHERE requirement_id=? AND project_id=? AND status!='trashed'", (req_id, project_id))
    return len(tickets)


async def _change(store, project_id, req_id, *, rerun, reason=""):
    timestamp = now_iso()
    target = "decomposed" if rerun else "cancelled"
    async with store.transaction() as conn:
        async with conn.execute("SELECT title, status FROM requirements WHERE id=? AND project_id=?", (req_id, project_id)) as cur:
            req = await cur.fetchone()
        if req is None:
            raise RequirementNotFound("需求不存在")
        previous, title = req["status"], req["title"]
        if not rerun and previous in ("completed", "cancelled"):
            label = "已完成" if previous == "completed" else "已取消"
            raise TerminalRequirement(f"需求已处于终态「{label}」，无需操作")
        count = await _update_children(conn, project_id, req_id, timestamp, rerun=rerun)
        fields = "status=?, updated_at=?" + (", completed_at=NULL" if rerun else "")
        await conn.execute(f"UPDATE requirements SET {fields} WHERE id=? AND project_id=?", (target, timestamp, req_id, project_id))
        detail = ({"message": "需求重新执行：所有工单已重置"} if rerun else
                  {"message": f"通过聊天助手关闭需求，原因: {reason}", "cancelled_tickets": count})
        log = {"id": generate_id("LOG"), "ticket_id": None, "requirement_id": req_id,
               "agent_type": "Orchestrator" if rerun else "ChatAssistant", "action": "rerun" if rerun else "update_status",
               "from_status": previous, "to_status": target, "detail": json.dumps(detail, ensure_ascii=False),
               "level": "info", "created_at": timestamp}
        await conn.execute("""INSERT INTO ticket_logs
            (id, project_id, requirement_id, agent_type, action, from_status, to_status, detail, level, created_at)
            VALUES (:id,:project_id,:requirement_id,:agent_type,:action,:from_status,:to_status,:detail,:level,:created_at)""",
                           {**log, "project_id": project_id})
    return title, previous, count, log


async def _publish(project_id, event, data):
    try:
        await event_manager.publish_to_project(project_id, event, data)
    except Exception:
        logger.warning("需求变更已提交，通知 %s 失败", event, exc_info=True)


async def close_confirmed(store, project_id, req_id, reason):
    title, previous, count, _ = await _change(store, project_id, req_id, rerun=False, reason=reason)
    await _publish(project_id, "requirement_status_changed",
                   {"id": req_id, "title": title, "from": previous, "to": "cancelled", "cancelled_tickets": count})
    message = f"需求「{title}」已关闭" + (f"，同时取消了 {count} 个工单" if count else "")
    return {"type": "requirement_closed", "requirement_id": req_id, "title": title, "from_status": previous,
            "to_status": "cancelled", "reason": reason, "cancelled_tickets": count, "message": message}


async def rerun(store, project_id, req_id):
    title, previous, count, log = await _change(store, project_id, req_id, rerun=True)
    await _publish(project_id, "log_added", log)
    await _publish(project_id, "requirement_status_changed",
                   {"requirement_id": req_id, "title": title, "from": previous, "to": "decomposed"})
    return {"status": "decomposed", "message": "需求已重置，工单将重新执行", "tickets_reset": count}
