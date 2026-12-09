"""用一个事务删除项目业务记录。外键始终启用，失败不触碰其他项目。"""


async def delete(store, project_id):
    project = (project_id,)
    tickets = "SELECT id FROM tickets WHERE project_id=:pid"
    requirements = "SELECT id FROM requirements WHERE project_id=:pid"
    scope = {"pid": project_id}
    async with store.transaction() as conn:
        async with conn.execute("SELECT id FROM projects WHERE id=?", project) as cur:
            if await cur.fetchone() is None:
                return False
        # 旧会话允许只保存工单/需求 ID 而没有项目 ID。
        await conn.execute(
            f"DELETE FROM llm_conversations WHERE project_id=:pid OR (project_id IS NULL AND "
            f"(ticket_id IN ({tickets}) OR requirement_id IN ({requirements})))", scope)
        for table in (
            "chat_messages", "chat_blackboards", "chat_sessions", "automation_tasks",
            "ticket_logs", "ticket_comments", "artifacts", "ticket_commands", "bugs", "failure_cases",
            "knowledge_index", "tickets_fts", "ci_builds", "project_environments",
        ):
            await conn.execute(f"DELETE FROM {table} WHERE project_id=?", project)
        for table in ("subtasks", "ticket_phase_status", "ticket_spec_versions"):
            await conn.execute(f"DELETE FROM {table} WHERE ticket_id IN ({tickets})", scope)
        # automation_runs、project_packs、project_skills 的外键自带 ON DELETE CASCADE。
        for table in ("tickets", "requirements", "milestones"):
            await conn.execute(f"DELETE FROM {table} WHERE project_id=?", project)
        await conn.execute("DELETE FROM projects WHERE id=?", project)
    return True
