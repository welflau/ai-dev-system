"""Data access for chat_history."""


async def recent_project(store, project_id, limit):
    return await store.fetch_all(
        """SELECT * FROM chat_messages WHERE project_id = ?
           ORDER BY created_at DESC, id DESC LIMIT ?""",
        (project_id, limit),
    )


async def session_summaries(store, message_project, project_id, limit):
    return await store.fetch_all(
        """SELECT s.id, s.title, s.source, s.created_at, s.updated_at,
                  COALESCE(c.message_count, 0) AS message_count
           FROM chat_sessions AS s
           LEFT JOIN (
               SELECT session_id, COUNT(id) AS message_count FROM chat_messages
               WHERE project_id = ? GROUP BY session_id
           ) AS c ON c.session_id = s.id
           WHERE s.project_id IS ?
           ORDER BY s.updated_at DESC, s.id ASC LIMIT ?""",
        (message_project, project_id, limit),
    )


async def project_messages(store, project_id, session_id, limit):
    return await store.fetch_all(
        """SELECT * FROM chat_messages
           WHERE project_id = ? AND session_id = ?
           ORDER BY created_at ASC, id ASC LIMIT ?""",
        (project_id, session_id, limit),
    )


async def global_messages(store, session_id, limit):
    return await store.fetch_all(
        """SELECT * FROM chat_messages
           WHERE session_id = ? AND project_id = '__global__'
           ORDER BY created_at ASC LIMIT ?""",
        (session_id, limit),
    )


def _message_project(project_id: str | None) -> str:
    # 全局会话归属为 SQL NULL，消息表使用项目占位符以满足外键约束。
    return "__global__" if project_id is None else project_id


async def clear_sessions(db, project_id):
    async with db.write_transaction() as conn:
        async with conn.execute("SELECT id FROM chat_sessions WHERE project_id IS ?", (project_id,)) as cur:
            session_ids = [row["id"] for row in await cur.fetchall()]
        if not session_ids:
            return []
        await conn.execute(
            "DELETE FROM chat_messages WHERE project_id = ? AND session_id IN "
            "(SELECT id FROM chat_sessions WHERE project_id IS ?)",
            (_message_project(project_id), project_id),
        )
        await conn.execute("DELETE FROM chat_sessions WHERE project_id IS ?", (project_id,))
    return session_ids


async def remove_session(db, project_id, session_id):
    async with db.write_transaction() as conn:
        async with conn.execute("DELETE FROM chat_sessions WHERE id = ? AND project_id IS ?",
                                (session_id, project_id)) as cursor:
            if not cursor.rowcount:
                return False
        await conn.execute("DELETE FROM chat_messages WHERE session_id = ? AND project_id = ?",
                           (session_id, _message_project(project_id)))
    return True


async def add_session(store, fields):
    return await store.insert("chat_sessions", fields)
