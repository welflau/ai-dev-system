"""Data access for cli_tasks."""


async def upsert(store, task_id, project_id, title, tool, status, output, duration_ms, created_at, updated_at, session_key, session_label):
    return await store.execute(
        """INSERT INTO cli_task_log (id, project_id, title, tool, status, output, duration_ms, created_at, updated_at, session_key, session_label)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                   status=excluded.status, output=excluded.output,
                   duration_ms=excluded.duration_ms, updated_at=excluded.updated_at,
                   session_key=excluded.session_key, session_label=excluded.session_label
               WHERE cli_task_log.project_id=excluded.project_id AND cli_task_log.status='running'""",
        (task_id, project_id, title, tool, status, output, duration_ms, created_at, updated_at, session_key, session_label),
    )


async def finish_running(store, status, duration_ms, timestamp, task_id, project_id):
    return await store.execute(
        'UPDATE cli_task_log SET status=?, duration_ms=?, updated_at=? WHERE id=? AND project_id=? AND '
        "status='running'",
        (status, duration_ms, timestamp, task_id, project_id),
    )


async def detail(store, task_id, project_id):
    return await store.fetch_one(
        'SELECT id, title, tool, status, output, duration_ms, created_at FROM cli_task_log WHERE id=? '
        'AND project_id=?',
        (task_id, project_id),
    )


async def recent(db, owner, session):
    sql = ("SELECT id, project_id, title, tool, status, output, duration_ms, created_at, session_key, session_label "
           "FROM cli_task_log WHERE project_id=?")
    params = (owner, session) if session else (owner,)
    if session:
        sql += " AND session_key=?"
    return await db.fetch_all(sql + " ORDER BY created_at DESC LIMIT 100", params)
