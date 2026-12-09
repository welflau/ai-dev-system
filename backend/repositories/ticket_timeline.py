"""工单时间轴所需的业务记录，所有查询限定到所请求的工单或项目。"""


async def logs_and_comments(store, ticket_id):
    logs = await store.fetch_all("SELECT * FROM ticket_logs WHERE ticket_id=? ORDER BY created_at,rowid", (ticket_id,))
    comments = await store.fetch_all("SELECT * FROM ticket_comments WHERE ticket_id=? ORDER BY created_at,rowid", (ticket_id,))
    return logs, comments


async def context(store, ticket_id):
    return await store.fetch_one(
        "SELECT t.id,t.project_id,t.status,t.result,t.type,p.traits FROM tickets t "
        "LEFT JOIN projects p ON p.id=t.project_id WHERE t.id=?", (ticket_id,))


async def conversations(store, ticket_id):
    return await store.fetch_all("SELECT id,created_at FROM llm_conversations WHERE ticket_id=? ORDER BY rowid", (ticket_id,))


async def commands(store, ticket_id):
    return await store.fetch_all("SELECT id,log_id FROM ticket_command_log WHERE ticket_id=?", (ticket_id,))


async def artifact_paths(store, ticket_id):
    return await store.fetch_all("SELECT path FROM artifacts WHERE ticket_id=?", (ticket_id,))


async def project_logs(store, project_id: str, limit: int = 100, offset: int = 0):
    """项目级日志：ticket_logs（Agent 操作）+ tool_audit_log（AI 聊天工具调用）合并返回"""
    # UNION：ticket_logs 保持原结构，tool_audit_log 适配同格式
    sql = """
        SELECT id, agent_type, action, from_status, to_status,
               requirement_id, ticket_id, project_id, detail, level, created_at
        FROM ticket_logs
        WHERE project_id = ?

        UNION ALL

        SELECT
            'tal-' || CAST(id AS TEXT) AS id,
            COALESCE(agent_type, 'ChatAssistant')  AS agent_type,
            'chat:' || tool_name                   AS action,
            NULL AS from_status,
            NULL AS to_status,
            NULL AS requirement_id,
            ticket_id,
            project_id,
            json_object('message',
                tool_name ||
                CASE WHEN duration_ms IS NOT NULL
                     THEN ' (' || ROUND(duration_ms) || 'ms)'
                     ELSE '' END
            ) AS detail,
            CASE WHEN success = 1 THEN 'info' ELSE 'error' END AS level,
            created_at
        FROM tool_audit_log
        WHERE project_id = ?

        ORDER BY created_at DESC
        LIMIT ? OFFSET ?
    """
    logs = await store.fetch_all(sql, (project_id, project_id, limit, offset))

    count_sql = """
        SELECT (
            (SELECT COUNT(*) FROM ticket_logs   WHERE project_id = ?) +
            (SELECT COUNT(*) FROM tool_audit_log WHERE project_id = ?)
        ) AS count
    """
    total = await store.fetch_one(count_sql, (project_id, project_id))
    return {"logs": logs, "total": total["count"] if total else 0}


async def command_logs(store, ticket_id: str, include_noise: int = 0):
    """工单执行期真实跑过的命令。

    默认过滤 `noise=1`（git status / rev-parse 这类例行 plumbing）。
    诊断时传 `?include_noise=1` —— 「什么都没跑」和「跑了但没输出」的区别，
    只有把噪音也拉出来才看得见。
    """
    where = "WHERE ticket_id = ?" + ("" if include_noise else " AND noise = 0")
    rows = await store.fetch_all(
        f"""SELECT id, log_id, source, tool, agent_type, command, cwd, exit_code,
                   status, duration_ms, output, output_bytes, truncated, noise, created_at
            FROM ticket_command_log {where} ORDER BY created_at ASC""",
        (ticket_id,),
    )
    return {"records": rows, "total": len(rows)}
