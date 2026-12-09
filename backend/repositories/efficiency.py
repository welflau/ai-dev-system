"""效率报表的项目范围和原始样本查询。"""


async def recent_requirements(store, project_id):
    return await store.fetch_all("""
        SELECT id, title, status, created_at, completed_at,
               CAST((julianday(COALESCE(completed_at, datetime('now'))) -
                     julianday(created_at)) AS INTEGER) AS days
        FROM requirements WHERE project_id = ?
        ORDER BY created_at DESC LIMIT 20
    """, (project_id,))


async def agent_times(store, project_id):
    return await store.fetch_all("""
        SELECT agent_type,
               COUNT(*) as calls,
               SUM(duration_ms) as total_ms,
               AVG(duration_ms) as avg_ms,
               SUM(COALESCE(input_tokens, 0))  as total_input_tokens,
               SUM(COALESCE(output_tokens, 0)) as total_output_tokens
        FROM llm_conversations
        WHERE project_id = ?
        GROUP BY agent_type
        ORDER BY total_ms DESC
    """, (project_id,))


async def rework_counts(store, project_id):
    return await store.fetch_all("""
        SELECT t.id, t.title,
               COUNT(tl.id) as rework_count
        FROM tickets t
        JOIN ticket_logs tl ON tl.ticket_id = t.id
        WHERE t.project_id = ? AND tl.action IN ('rework', 'fix_issues')
        GROUP BY t.id
        ORDER BY rework_count DESC
        LIMIT 10
    """, (project_id,))


async def probe_artifacts(store, project_id):
    return await store.fetch_all("""
        SELECT content FROM artifacts
        WHERE project_id = ? AND type = 'prd'
        LIMIT 50
    """, (project_id,))


async def ticket_distribution(store, project_id):
    return await store.fetch_all("""
        SELECT status, COUNT(*) as cnt
        FROM tickets WHERE project_id = ?
        GROUP BY status ORDER BY cnt DESC
    """, (project_id,))
