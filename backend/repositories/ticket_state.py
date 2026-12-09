"""在一次提交中变更工单状态并写审计日志，提交成功后再通知订阅者。"""
import json
import logging
from collections.abc import Awaitable, Callable

from aiosqlite import Connection

from database import Database
from events import event_manager
from utils import generate_id, now_iso

logger = logging.getLogger(__name__)
_ANY_RUN = object()  # 人工操作不需要派单令牌；Agent 传 None 则必须匹配数据库 NULL。


async def change_in_transaction(conn, *, project_id, ticket_id, expected, target, timestamp, expected_run=_ANY_RUN):
    """复用已有事务。调用方负责同次提交的审计，以及提交后的通知。"""
    async with conn.execute(
        "UPDATE tickets SET status=?, updated_at=? WHERE id=? AND project_id=? AND status=? "
        "AND (? OR active_run_id IS ?)",
        (target, timestamp, ticket_id, project_id, expected, expected_run is _ANY_RUN,
         None if expected_run is _ANY_RUN else expected_run),
    ) as update:
        return update.rowcount == 1


async def transition(
    store: Database, *, project_id: str, ticket_id: str, expected: str, target: str,
    action: str, agent: str | None, detail: dict,
    write_related: Callable[[Connection, str], Awaitable[None]] | None = None,
    publish_log: bool = False, event_name: str | None = "ticket_status_changed", event_payload: dict | None = None,
    expected_run=_ANY_RUN, level: str = "info",
) -> bool:
    """工单不属于该项目或状态已变化时返回 False，不写日志，也不发事件。"""
    log = await commit_transition(
        store, project_id=project_id, ticket_id=ticket_id, expected=expected, target=target, action=action,
        agent=agent, detail=detail, write_related=write_related, expected_run=expected_run, level=level,
        load_log=publish_log,
    )
    if log is None:
        return False
    if publish_log:
        await _publish(project_id, "log_added", log)
    if event_name is not None:
        await _publish(project_id, event_name, event_payload if event_payload is not None else {
            "ticket_id": ticket_id, "from": expected, "to": target,
        })
    return True


async def commit_transition(
    store, *, project_id, ticket_id, expected, target, action, agent, detail,
    write_related=None, expected_run=_ANY_RUN, level="info", load_log=True,
):
    """只提交，不发事件。返回已提交的日志（可只取 ID）；过期快照返回 None。"""
    async with store.transaction() as conn:
        return await record_in_transaction(
            conn, project_id=project_id, ticket_id=ticket_id, expected=expected, target=target, action=action,
            agent=agent, detail=detail, write_related=write_related, expected_run=expected_run, level=level, load_log=load_log,
        )


async def record_in_transaction(
    conn, *, project_id, ticket_id, expected, target, action, agent, detail,
    write_related=None, expected_run=_ANY_RUN, level="info", load_log=True,
):
    """把状态、随附字段和审计加入当前事务；调用方提交后才能通知。"""
    if expected == target and write_related is None:
        return None
    timestamp = now_iso()
    if not await change_in_transaction(conn, project_id=project_id, ticket_id=ticket_id, expected=expected,
                                       target=target, timestamp=timestamp, expected_run=expected_run):
        return None
    if write_related is not None:
        await write_related(conn, timestamp)
    if isinstance(expected_run, str) and expected_run and action != "assign":
        detail = {**detail, "dispatch_run_id": expected_run}
    return await append_log_in_transaction(
        conn, project_id=project_id, ticket_id=ticket_id, expected=expected, target=target, agent=agent,
        action=action, detail=detail, level=level, timestamp=timestamp, load_log=load_log,
    )


async def append_log_in_transaction(conn, *, project_id, ticket_id, expected, target, agent, action,
                                    detail, level, timestamp, load_log=True):
    """从当前工单取需求和项目归属，同一事务可追加投票等没有状态迁移的审计。"""
    log_id = generate_id("LOG")
    await conn.execute(
        """INSERT INTO ticket_logs
           (id, ticket_id, project_id, requirement_id, agent_type, action,
            from_status, to_status, detail, level, created_at)
           SELECT ?, id, project_id, requirement_id, ?, ?, ?, ?, ?, ?, ?
             FROM tickets WHERE id=? AND project_id=?""",
        (log_id, agent, action, expected, target,
         json.dumps(detail, ensure_ascii=False), level, timestamp, ticket_id, project_id),
    )
    if load_log:
        async with conn.execute(
            """SELECT id, ticket_id, requirement_id, agent_type, action, from_status, to_status,
                      detail, level, created_at FROM ticket_logs WHERE id=?""", (log_id,)
        ) as cursor:
            log = dict(await cursor.fetchone())
    return log if load_log else {"id": log_id}


async def publish_log(project_id, log):
    await _publish(project_id, "log_added", log)


async def _publish(project_id, event, data):
    try:
        await event_manager.publish_to_project(project_id, event, data)
    except Exception:
        logger.warning("工单 %s 已提交，推送 %s 失败", data["ticket_id"], event, exc_info=True)
