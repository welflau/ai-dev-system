"""旧工单验证记录。只使用 v1 已迁移的列和标准工单审计表。"""
from repositories.ticket_state import record_in_transaction


async def history(store, project_id, ticket_id):
    return await store.fetch_all(
        """SELECT * FROM ticket_logs WHERE project_id=? AND ticket_id=?
           AND action IN ('verification_approved','verification_rejected') ORDER BY created_at DESC,rowid DESC""",
        (project_id,ticket_id),
    )


async def pending_or_recent(store, project_id):
    return await store.fetch_all(
        """SELECT t.*,r.title AS requirement_title FROM tickets t LEFT JOIN requirements r
               ON r.id=t.requirement_id AND r.project_id=t.project_id
           WHERE t.project_id=? AND t.verification_status IS NOT NULL AND t.verification_status!='pending'
             AND (t.verification_status!='approved' OR unixepoch(t.updated_at,'utc') > unixepoch('now','-1 hour'))
           ORDER BY t.created_at""", (project_id,),
    )


async def decide(store, ticket, *, approved, target, reviewer, notes):
    pid, tid = ticket["project_id"], ticket["id"]
    outcome = "approved" if approved else "rejected"
    async with store.transaction() as conn:
        async with conn.execute("SELECT verification_status FROM tickets WHERE project_id=? AND id=?", (pid,tid)) as cur:
            row = await cur.fetchone()
        if not row or row["verification_status"] != ticket["verification_status"]:
            return False

        async def reviewer_fields(conn, timestamp):
            await conn.execute("UPDATE tickets SET verification_status=?,verified_by=?,verification_date=?,verification_notes=? "
                               "WHERE project_id=? AND id=?", (outcome,reviewer,timestamp,notes,pid,tid))
        log = await record_in_transaction(
            conn, project_id=pid, ticket_id=tid, expected=ticket["status"], expected_run=ticket["active_run_id"],
            target=target, agent=reviewer, action="verification_"+outcome, level="info",
            detail={"message":"验证结果: "+("通过" if approved else "不通过"), "verified_by":reviewer, "notes":notes},
            write_related=reviewer_fields, load_log=False,
        )
        return log is not None
