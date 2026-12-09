"""轮询器在写回前复查心跳和需求是否仍允许执行。"""
from repositories.ticket_state import record_in_transaction


async def commit(store, row, target, action, detail):
    pid, tid = row["project_id"], row["id"]
    async with store.transaction() as conn:
        async with conn.execute(
            """SELECT 1 FROM tickets t WHERE t.id=? AND t.project_id=? AND t.updated_at IS ?
               AND NOT EXISTS (SELECT 1 FROM requirements r WHERE r.id=t.requirement_id
                   AND r.project_id=t.project_id AND r.status IN ('paused','cancelled'))""",
            (tid, pid, row["updated_at"]),
        ) as cursor:
            if not await cursor.fetchone():
                return None
        return await record_in_transaction(
            conn, project_id=pid, ticket_id=tid, expected=row["status"], expected_run=row.get("active_run_id"),
            target=target, action=action, agent="Orchestrator", level="warning", detail=detail,
        )
