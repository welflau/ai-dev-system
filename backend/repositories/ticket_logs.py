"""工单日志查询。先筛选动作，再取当前工单最新的拒绝说明。"""
from __future__ import annotations

import json
from utils import generate_id
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from database import Database


async def latest_rejection(store: Database, ticket_id: str) -> dict | None:
    return await store.fetch_one(
        """SELECT detail FROM ticket_logs WHERE ticket_id = ? AND action = 'reject'
           ORDER BY created_at DESC LIMIT 1""", (ticket_id,),
    )


async def count_by_agent(store, project_id):
    return await store.fetch_all("SELECT agent_type, COUNT(*) AS count FROM ticket_logs WHERE project_id=? "
                                 "AND agent_type IS NOT NULL GROUP BY agent_type", (project_id,))


async def for_ticket(store, ticket_id):
    return await store.fetch_all(
        "SELECT * FROM ticket_logs WHERE ticket_id = ? ORDER BY created_at DESC", (ticket_id,),
    )


async def for_requirement(store, requirement_id):
    return await store.fetch_all(
        "SELECT * FROM ticket_logs WHERE requirement_id = ? ORDER BY created_at DESC", (requirement_id,),
    )


async def previous_status(store, ticket_id, action):
    row = await store.fetch_one(
        "SELECT from_status FROM ticket_logs WHERE ticket_id=? AND action=? ORDER BY created_at DESC LIMIT 1",
        (ticket_id, action),
    )
    return (row or {}).get("from_status")


async def update_operation_detail(store, log_id, project_id, ticket_id, action, detail):
    return await store.update("ticket_logs", {"detail": detail},
                              "id=? AND project_id=? AND ticket_id=? AND action=?", (log_id, project_id, ticket_id, action))


async def recent_for_ticket(store, project_id, ticket_id):
    return await store.fetch_all(
        "SELECT * FROM ticket_logs WHERE ticket_id=? AND (project_id=? OR project_id IS NULL) ORDER BY created_at DESC LIMIT 100",
        (ticket_id, project_id),
    )


async def append_layer(conn, ticket_id, project_id, action, layer, detail, timestamp, *, level="info", before=None, after=None):
    """与调用方的状态/阶段信息在同一事务提交。"""
    await conn.execute(
        """INSERT INTO ticket_logs(id,ticket_id,project_id,requirement_id,agent_type,action,layer,level,
                                   detail,from_status,to_status,created_at)
           SELECT ?,id,project_id,requirement_id,?,?,?,?,?,?,?,? FROM tickets WHERE id=? AND project_id=?""",
        (generate_id("LOG"), layer, action, layer, level, json.dumps(detail, ensure_ascii=False),
         before, after, timestamp, ticket_id, project_id),
    )


async def latest_error(store, pid, tid):
    return await store.fetch_one("SELECT agent_type,action,detail,from_status FROM ticket_logs "
        "WHERE ticket_id=? AND (project_id=? OR project_id IS NULL) AND level='error' ORDER BY created_at DESC,rowid DESC LIMIT 1",
        (tid,pid))


async def add(store, fields):
    return await store.insert("ticket_logs", fields)


async def had_repair_cycle(store, ticket_id):
    row = await store.fetch_one(
        "SELECT count(*) as n FROM ticket_logs "
        "WHERE ticket_id = ? AND action IN ('reject', 'error', 'reflection')", (ticket_id,),
    )
    return bool(row and row["n"])


async def recent_for_diagnosis(store, ticket_id):
    return await store.fetch_all(
        'SELECT agent_type, action, from_status, to_status, detail, created_at FROM ticket_logs WHERE '
        'ticket_id = ? ORDER BY created_at DESC LIMIT 10',
        (ticket_id,),
    )


async def action_detail(store, log_id):
    return await store.fetch_one(
        'SELECT action, detail FROM ticket_logs WHERE id = ?',
        (log_id,),
    )


async def latest_reject_action(store, ticket_id):
    return await store.fetch_one(
        "SELECT action, detail FROM ticket_logs WHERE ticket_id = ? AND action = 'reject' ORDER BY "
        'created_at DESC LIMIT 1',
        (ticket_id,),
    )


async def latest_retry_reset(store, ticket_id):
    return await store.fetch_one(
        """SELECT created_at FROM ticket_logs
               WHERE ticket_id = ? AND action IN ('unblock', 'reject_reset')
               ORDER BY created_at DESC LIMIT 1""",
        (ticket_id,),
    )


async def last_assignment_source(store, ticket_id, status):
    return await store.fetch_one(
        """SELECT from_status FROM ticket_logs
                   WHERE ticket_id = ? AND action = 'assign' AND to_status = ?
                   ORDER BY created_at DESC LIMIT 1""",
        (ticket_id, status),
    )


async def chronological_for_requirement(store, requirement_id):
    return await store.fetch_all(
        'SELECT * FROM ticket_logs WHERE requirement_id = ? ORDER BY created_at',
        (requirement_id,),
    )


async def count_rejections(db, ticket_id, to_status, since):
    sql = "SELECT COUNT(*) AS c FROM ticket_logs WHERE ticket_id = ? AND action = 'reject'"
    params: list = [ticket_id]
    if to_status:
        sql += " AND to_status = ?"
        params.append(to_status)
    if since:
        sql += " AND created_at > ?"
        params.append(since)

    row = await db.fetch_one(sql, tuple(params))
    return (row or {}).get("c", 0) or 0


async def recent_rejections(db, ticket_id, since):
    sql = """SELECT detail, to_status FROM ticket_logs
                 WHERE ticket_id = ? AND action = 'reject'"""
    params: list = [ticket_id]
    if since:
        sql += " AND created_at > ?"
        params.append(since)
    sql += " ORDER BY created_at DESC LIMIT 20"
    return await db.fetch_all(sql, tuple(params))


async def count_acceptance_retries(db, ticket_id, since):
    sql = ("SELECT COUNT(*) AS c FROM ticket_logs "
           "WHERE ticket_id = ? AND action = 'acceptance_retry'")
    params: list = [ticket_id]
    if since:
        sql += " AND created_at > ?"
        params.append(since)
    row = await db.fetch_one(sql, tuple(params))
    return (row or {}).get("c", 0) or 0


async def count_zombie_resets(db, ticket_id, status, since):
    sql = """SELECT COUNT(*) AS c FROM ticket_logs
                 WHERE ticket_id = ? AND action = 'zombie_reset' AND from_status = ?"""
    params: list = [ticket_id, status]
    if since:
        sql += " AND created_at > ?"
        params.append(since)
    row = await db.fetch_one(sql, tuple(params))
    return (row or {}).get("c", 0) or 0
