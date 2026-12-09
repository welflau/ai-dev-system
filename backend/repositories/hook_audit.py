async def totals(store, since):
    return await store.fetch_one(
            "SELECT COUNT(*) as total, COALESCE(SUM(CASE WHEN success=0 THEN 1 ELSE 0 END),0) as errors "
            "FROM tool_audit_log WHERE created_at >= ?",
            (since,),
        )


async def by_tool(store, since):
    return await store.fetch_all(
            """SELECT tool_name,
                      COUNT(*)                                       AS calls,
                      SUM(CASE WHEN success=0 THEN 1 ELSE 0 END)   AS errors,
                      ROUND(AVG(duration_ms), 1)                    AS avg_ms
               FROM tool_audit_log
               WHERE created_at >= ?
               GROUP BY tool_name
               ORDER BY calls DESC
               LIMIT 20""",
            (since,),
        )


async def global_logs(store, since, limit):
    return await store.fetch_all(
        """SELECT tool_name, agent_type, duration_ms, success,
                  input_summary, output_summary, error_msg, created_at
           FROM tool_audit_log
           WHERE project_id IS NULL AND created_at >= ?
           ORDER BY created_at DESC LIMIT ?""",
        (since, limit),
    )
