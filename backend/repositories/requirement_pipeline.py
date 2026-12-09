"""流水线展示所需的工单、日志计数及需求日志，不按工单逐条取子任务或日志正文。"""


async def tickets(store, project_id, req_id):
    return await store.fetch_all("""
        SELECT t.id, t.title, t.status, t.result, t.started_at, t.completed_at, COUNT(l.id) AS log_count
        FROM tickets t LEFT JOIN ticket_logs l ON l.ticket_id=t.id AND l.project_id=t.project_id
        WHERE t.project_id=? AND t.requirement_id=? AND t.status!='trashed' GROUP BY t.id ORDER BY t.sort_order, t.created_at, t.rowid
        """, (project_id, req_id))


async def analysis_times(store, project_id, req_id):
    rows = await store.fetch_all(
        "SELECT created_at FROM ticket_logs WHERE requirement_id=? AND project_id=? AND agent_type='ProductAgent'",
        (req_id, project_id))
    return [r["created_at"] for r in rows]


async def recent_logs(store, project_id, req_id):
    return await store.fetch_all(
        "SELECT * FROM ticket_logs WHERE requirement_id=? AND project_id=? ORDER BY created_at DESC LIMIT 100",
        (req_id, project_id))
