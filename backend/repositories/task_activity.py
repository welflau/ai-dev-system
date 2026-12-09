"""正在执行和等待的工单、CI 构建。项目作用域和排序在 SQL 中限定。"""


async def running_tickets(store, project_id):
    scope = " AND t.project_id = ?" if project_id else ""
    return await store.fetch_all(
        f"""SELECT t.id, t.title, t.status, t.assigned_agent, t.current_action,
                      t.updated_at, t.created_at, t.project_id, p.name AS project_name
               FROM tickets t
               LEFT JOIN projects p ON p.id = t.project_id
               WHERE (t.status IN ('running','in_progress','executing')
                      OR t.status LIKE '%_in_progress'){scope}
               ORDER BY t.updated_at DESC
               LIMIT 20""",
        (project_id,) if project_id else (),
    )


async def pending_tickets(store, project_id):
    scope = " AND t.project_id = ?" if project_id else ""
    return await store.fetch_all(
        f"""SELECT t.id, t.title, t.status, t.project_id, t.created_at,
                      p.name AS project_name
               FROM tickets t
               LEFT JOIN projects p ON p.id = t.project_id
               WHERE t.status IN ('pending','queued','todo'){scope}
               ORDER BY t.created_at ASC
               LIMIT 10""",
        (project_id,) if project_id else (),
    )


async def active_builds(store, project_id):
    scope = " AND b.project_id = ?" if project_id else ""
    return await store.fetch_all(
        f"""SELECT b.id, b.project_id, b.build_type, b.status, b.created_at,
                      b.raw_output_tail, p.name AS project_name
               FROM ci_builds b
               LEFT JOIN projects p ON p.id = b.project_id
               WHERE b.status IN ('running','pending'){scope}
               ORDER BY b.created_at DESC
               LIMIT 10""",
        (project_id,) if project_id else (),
    )
