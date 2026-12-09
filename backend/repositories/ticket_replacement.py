"""关闭被替代的工单、派生新工单和记录来源必须一起提交。"""
import json

from repositories.ticket_state import change_in_transaction
from utils import generate_id, now_iso


async def replace(store, *, project_id, ticket_id, snapshot, title, description, reason):
    if snapshot["status"] == "cancelled":
        return None
    async with store.transaction() as conn:
        ts = now_iso()
        if not await change_in_transaction(conn, project_id=project_id, ticket_id=ticket_id, expected=snapshot["status"],
                                           expected_run=snapshot.get("active_run_id"), target="cancelled", timestamp=ts):
            return None
        new_id = generate_id("TK")
        await conn.execute(
            """INSERT INTO tickets(id,requirement_id,project_id,title,description,type,module,priority,
                       sort_order,status,assigned_agent,source_ticket_id,estimated_hours,created_at,updated_at)
               SELECT ?,requirement_id,project_id,?,?,type,module,priority,0,'pending',assigned_agent,id,estimated_hours,?,?
               FROM tickets WHERE id=? AND project_id=?""", (new_id, title, description, ts, ts, ticket_id, project_id),
        )
        await conn.execute("UPDATE tickets SET change_count=COALESCE(change_count,0)+1 WHERE id=? AND project_id=?",
                           (ticket_id, project_id))
        await conn.execute(
            """INSERT INTO ticket_logs(id,project_id,requirement_id,ticket_id,agent_type,action,from_status,to_status,
                                       detail,level,layer,created_at)
               SELECT ?,project_id,requirement_id,id,'harness','breaking_change',?,'cancelled',?,'info','harness',?
                 FROM tickets WHERE id=? AND project_id=?""",
            (generate_id("LOG"), snapshot["status"], json.dumps({"new_ticket_id": new_id, "reason": reason},
             ensure_ascii=False), ts, ticket_id, project_id),
        )
    return new_id
