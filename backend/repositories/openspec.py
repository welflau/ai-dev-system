"""项目范围内的规格版本及仪表盘统计。"""


from repositories import ticket_state, ticket_logs
from utils import now_iso


async def ticket_stage(store, project_id, ticket_id):
    return await store.fetch_one("SELECT openspec_stage FROM tickets WHERE id=? AND project_id=?", (ticket_id, project_id))


async def versions(store, project_id, ticket_id):
    return await store.fetch_all(
        "SELECT v.version,v.change_summary,v.created_at,v.content FROM ticket_spec_versions v "
        "JOIN tickets t ON v.ticket_id=t.id WHERE t.project_id=? AND t.id=? ORDER BY v.version",
        (project_id, ticket_id),
    )


async def coverage(store, project_id):
    return await store.fetch_one(
        """WITH activated AS (SELECT DISTINCT ticket_id FROM ticket_logs
               WHERE project_id=? AND action='superpowers_skill')
           SELECT COUNT(*) AS total,COUNT(t.openspec_stage) AS spec_count,
               COUNT(CASE WHEN t.openspec_stage='proposed' THEN 1 END) AS proposed,
               COUNT(CASE WHEN t.openspec_stage='verified' THEN 1 END) AS verified,
               COUNT(CASE WHEN t.openspec_stage='archived' THEN 1 END) AS archived,
               COUNT(CASE WHEN t.status='done' THEN 1 END) AS done,
               COUNT(CASE WHEN t.change_count>0 THEN 1 END) AS changed,
               COUNT(a.ticket_id) AS activated
           FROM tickets t LEFT JOIN activated a ON a.ticket_id=t.id
           WHERE t.project_id=? AND t.status!='cancelled'""", (project_id, project_id),
    )


async def verification_snapshot(store, project_id, ticket_id):
    return await store.fetch_one(
        "SELECT id,project_id,status,active_run_id,openspec_stage FROM tickets WHERE project_id=? AND id=?",
        (project_id, ticket_id),
    )


async def record_verification(store, snapshot, rc, output, block_on_fail):
    """锁内核对状态、执行批次和规范阶段；标记和审计必须同时成功。"""
    pid, tid = snapshot["project_id"], snapshot["id"]
    before, run, stage = snapshot["status"], snapshot["active_run_id"], snapshot["openspec_stage"]
    ts = now_iso()
    async with store.transaction() as conn:
        async with conn.execute("SELECT 1 FROM tickets WHERE project_id=? AND id=? AND status=? "
                                "AND active_run_id IS ? AND openspec_stage IS ?", (pid,tid,before,run,stage)) as cur:
            if not await cur.fetchone():
                return False
        blocked = rc != 0 and block_on_fail
        if rc == 0:
            await conn.execute("UPDATE tickets SET openspec_stage='verified',updated_at=? WHERE id=? AND project_id=?",
                               (ts,tid,pid))
        elif blocked and not await ticket_state.change_in_transaction(conn, project_id=pid, ticket_id=tid, expected=before,
                                                      target="blocked", expected_run=run, timestamp=ts):
            return False
        detail = {"rc":rc,"output":output[:300 if rc == 0 else 400]}
        if rc != 0:
            detail["block_on_fail"] = block_on_fail
        await ticket_logs.append_layer(conn,tid,pid,"openspec_verify" if rc == 0 else "openspec_verify_failed",
                                      "spec",detail,ts,level="info" if rc == 0 else "warning",
                                      before=before if blocked else None,after="blocked" if blocked else None)
    return True
