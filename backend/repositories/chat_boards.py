"""Data access for chat_boards."""


async def snapshot(store, project_id, session_id):
    return await store.fetch_one(
        'SELECT state_json FROM chat_blackboards WHERE project_id=? AND session_id=?',
        (project_id, session_id),
    )


async def save_in_transaction(store, session_id, project_id, state, version, timestamp):
    return await store.execute(
        """
            INSERT INTO chat_blackboards(session_id, project_id, state_json, version, updated_at)
            VALUES (?,?,?,?,?)
            ON CONFLICT(project_id, session_id) DO UPDATE SET
                state_json=excluded.state_json, version=excluded.version, updated_at=excluded.updated_at
        """,
        (session_id, project_id, state, version, timestamp),
    )
