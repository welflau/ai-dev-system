"""工单对话的数据源。汇总视图按项目批量查；详情仅在确认工单所属项目后按工单 ID 查。"""


async def project_tickets(store, project_id):
    return await store.fetch_all(
        "SELECT id, title, status, active_run_id FROM tickets WHERE project_id=? ORDER BY created_at", (project_id,))


def _scope(project_id, ticket_id):
    return (("project_id=? AND ticket_id IS NOT NULL", (project_id,)) if ticket_id is None
            else ("project_id=? AND ticket_id=?", (project_id, ticket_id)))


async def conversations(store, project_id, ticket_id=None):
    where, key = _scope(project_id, ticket_id)
    return await store.fetch_all(
        f"""SELECT id, ticket_id, agent_type, action, model, input_tokens, output_tokens, duration_ms,
                   status, created_at, started_at, dispatch_run_id, messages, response, tools_json FROM llm_conversations
            WHERE {where} ORDER BY created_at""", key)


async def logs(store, project_id, actions, ticket_id=None):
    where, key = _scope(project_id, ticket_id)
    marks = ", ".join("?" for _ in actions)
    return await store.fetch_all(
        f"""SELECT id, ticket_id, agent_type, action, from_status, to_status, detail, level, created_at
            FROM ticket_logs WHERE {where} AND action IN ({marks}) ORDER BY created_at""", (*key, *actions))


async def comments(store, project_id, ticket_id=None):
    where, key = _scope(project_id, ticket_id)
    return await store.fetch_all(
        f"""SELECT id, ticket_id, author, author_type, content, phase, reply_to_comment_id, created_at
            FROM ticket_comments WHERE {where} ORDER BY created_at""", key)


async def transitions(store, project_id, ticket_id=None):
    # Return only identity evidence, never raw tool output, error bodies or prompts.
    where = "project_id=?" + (" AND ticket_id=?" if ticket_id is not None else "")
    args = (project_id,) if ticket_id is None else (project_id, ticket_id)
    return await store.fetch_all(f"""
        SELECT id, ticket_id, agent_type, action, from_status, to_status, created_at,
               CASE WHEN json_valid(detail) THEN json_extract(detail,'$.dispatch_run_id') END AS run_id,
               CASE WHEN json_valid(detail) THEN coalesce(json_extract(detail,'$.task_action'),
                    json_extract(detail,'$.action')) END AS task_action,
               CASE WHEN json_valid(detail) THEN json_extract(detail,'$.skill_id') END AS skill_id
        FROM ticket_logs WHERE {where} AND ticket_id IS NOT NULL AND to_status IS NOT NULL
              AND to_status != '' AND from_status IS NOT to_status ORDER BY ticket_id,created_at,rowid""", args)
