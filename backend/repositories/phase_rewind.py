"""原子重置阶段计数；超过重置上限时，状态与审计也在同一事务。"""
from repositories import ticket_state, ticket_logs
from utils import now_iso


async def reset(store, project_id, ticket_id, phases, reason, limit, terminal):
    async with store.transaction() as conn:
        async with conn.execute("SELECT status,type,active_run_id FROM tickets WHERE project_id=? AND id=?",
                                (project_id,ticket_id)) as cur:
            ticket = await cur.fetchone()
        if ticket is None or ticket["status"] in terminal:
            return None
        phase = phases[0]
        async with conn.execute("SELECT reset_count FROM ticket_phase_status WHERE ticket_id=? AND phase=?",
                                (ticket_id,phase)) as cur:
            row = await cur.fetchone()
        count = (row["reset_count"] if row else 0) + 1
        ts = now_iso()
        detail = {"from_phase": phase, "phases": phases, "reason": reason, "reset_count": count}
        if count > limit:
            if not await ticket_state.change_in_transaction(conn, project_id=project_id, ticket_id=ticket_id,
                    expected=ticket["status"], target="blocked", expected_run=ticket["active_run_id"], timestamp=ts):
                return None
            await ticket_logs.append_layer(conn,ticket_id,project_id,"phase_reset_limit","harness",detail,ts,
                                           level="error",before=ticket["status"],after="blocked")
        else:
            await conn.executemany(
                """INSERT INTO ticket_phase_status(ticket_id,phase,status,reset_count,last_reset_reason,last_reset_at)
                   VALUES(?,?,'pending',1,?,?) ON CONFLICT(ticket_id,phase) DO UPDATE SET
                   status='pending',reset_count=reset_count+1,last_reset_reason=excluded.last_reset_reason,
                   last_reset_at=excluded.last_reset_at,completed_at=NULL""",
                [(ticket_id,p,reason,ts) for p in phases],
            )
            await ticket_logs.append_layer(conn,ticket_id,project_id,"phase_reset","harness",detail,ts)
        return count, dict(ticket)
