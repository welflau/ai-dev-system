"""聊天确认卡使用项目最近的会话；注册待确认状态时不覆盖终态。"""
async def latest_session(store, project_id):
    row = await store.fetch_one(
        "SELECT id FROM chat_sessions WHERE project_id=? ORDER BY last_active_at DESC LIMIT 1", (project_id,))
    return row["id"] if row else "default"


async def mark_pending(store, project_id, message_id):
    await store.execute(
        "UPDATE chat_messages SET action_state='pending' WHERE project_id=? AND id=? "
        "AND (action_state IS NULL OR action_state='')", (project_id, message_id))



async def video_gates(store, project_id, ticket_id):
    # 先按工单筛选，避免同项目的高频确认卡将它挤出列表；跳过历史非 JSON 记录。
    return await store.fetch_all(
        """SELECT id, session_id, action_data, action_state, created_at FROM chat_messages
           WHERE project_id=? AND action_type='confirm_video_gate'
             AND CASE WHEN json_valid(action_data) THEN CAST(json_extract(action_data,'$.ticket_id') AS TEXT) END = ?
           ORDER BY created_at DESC, rowid DESC""", (project_id, ticket_id))


async def message_state(store, message_id):
    return await store.fetch_one("SELECT action_state FROM chat_messages WHERE id=?", (message_id,))


async def recent_ticket_named(store, project_id, title):
    return await store.fetch_one(
        """SELECT id, title, created_at FROM tickets
               WHERE project_id = ? AND title = ? AND status != 'cancelled'
               ORDER BY created_at DESC LIMIT 1""",
        (project_id, title),
    )


async def mark_executed(store, result, message_id):
    return await store.execute(
        "UPDATE chat_messages SET action_state='executed', action_result=? WHERE id=?",
        (result, message_id),
    )
