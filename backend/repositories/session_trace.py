"""Scoped SQL for chat trace queries. NULL project ownership and the global message marker are distinct."""

# 调用表没有 session_id。带 project_id 的调用只需在本项目内唯一归属；
# 不带 project_id 的历史调用（含全局聊天）则需要轮次在所有消息中唯一归属。
# ?1 是消息项目标记，?2 是会话 ID；不把整个长会话展开成 IN 参数列表。
_TURN_SCOPE = """
    WITH turn_scope AS (
        SELECT turn_id,
               MAX(project_id IS NOT ?1 OR session_id IS NOT ?2) AS used_elsewhere,
               MAX(project_id IS ?1 AND session_id IS NOT ?2) AS reused_in_project
        FROM chat_messages
        WHERE turn_id IN (
            SELECT turn_id FROM chat_messages WHERE project_id = ?1 AND session_id = ?2 AND turn_id != ''
        )
        GROUP BY turn_id
    )
"""
_CALL_FILTER = """
    JOIN turn_scope AS s ON s.turn_id = c.turn_id
    WHERE (c.project_id = ?1 AND s.reused_in_project = 0)
       OR (c.project_id IS NULL AND s.used_elsewhere = 0)
    ORDER BY COALESCE(c.started_at, c.created_at), c.id
"""
_LLMS = _TURN_SCOPE + """
    SELECT c.id, agent_type, action, model, input_tokens, output_tokens, duration_ms,
           cost_usd, status, tools_json, c.turn_id, started_at, created_at
    FROM llm_conversations AS c
""" + _CALL_FILTER
_TOOLS = _TURN_SCOPE + """
    SELECT c.id, tool_name, agent_type, duration_ms, success, input_summary, output_summary,
           error_msg, c.turn_id, started_at, created_at
    FROM tool_audit_log AS c
""" + _CALL_FILTER


async def session_row(db, session_id, *, owner=None, infer_owner=False):
    sql = "SELECT title, project_id FROM chat_sessions WHERE id = ?"
    if infer_owner:
        return await db.fetch_one(sql, (session_id,))
    return await db.fetch_one(sql + " AND project_id IS ?", (session_id, owner))


async def messages(db, params):
    return await db.fetch_all(
        """SELECT id, project_id, role, content, action_type, action_data, thinking_json,
                  turn_id, api_format, cli_type, llm_model, created_at
           FROM chat_messages WHERE project_id = ? AND session_id = ? ORDER BY created_at, id""", params)


async def model_calls(db, params):
    return await db.fetch_all(_LLMS, params)


async def tool_calls(db, params):
    return await db.fetch_all(_TOOLS, params)


async def summary_calls(db, params):
    return await db.fetch_all(_TURN_SCOPE + """
        SELECT c.turn_id, c.model, c.action, c.input_tokens, c.output_tokens, c.cost_usd
        FROM llm_conversations AS c
    """ + _CALL_FILTER, params)


async def message_summary(db, params):
    stats = await db.fetch_one("""
        SELECT COUNT(*) AS messages, COUNT(DISTINCT NULLIF(turn_id, '')) AS turns
        FROM chat_messages WHERE project_id = ? AND session_id = ?
    """, params)
    latest_user = await db.fetch_one("""
        SELECT turn_id FROM chat_messages WHERE project_id = ? AND session_id = ? AND role = 'user'
        ORDER BY created_at DESC, id DESC LIMIT 1
    """, params)
    latest_model = await db.fetch_one("""
        SELECT llm_model, api_format, cli_type FROM chat_messages
        WHERE project_id = ? AND session_id = ? AND role = 'assistant' AND llm_model != ''
        ORDER BY created_at DESC, id DESC LIMIT 1
    """, params)
    return stats, (latest_user or {}).get("turn_id"), latest_model or {}


async def media_summary(db, params):
    return await db.fetch_all("""
        SELECT id, kind, provider, engine, status FROM ai_gen_tasks
        WHERE session_id = ?2 AND (project_id = ?1 OR (?1 = '__global__' AND NULLIF(project_id, '') IS NULL))
        ORDER BY created_at DESC, id DESC LIMIT 12
    """, params)
