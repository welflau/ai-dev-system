"""删除单个需求所拥有的记录；共享的项目聊天与独立缺陷有自己的生命周期。"""


async def delete_for_project(store, project_id, requirement_id):
    keys = {"project": project_id, "req": requirement_id}
    tickets = "SELECT id FROM tickets WHERE requirement_id=:req AND project_id=:project"
    subtasks = f"SELECT id FROM subtasks WHERE ticket_id IN ({tickets})"
    owned = f"(requirement_id=:req OR ticket_id IN ({tickets}))"
    async with store.transaction() as conn:
        async with conn.execute("SELECT 1 FROM requirements WHERE id=:req AND project_id=:project", keys) as cur:
            if await cur.fetchone() is None:
                return False

        # 日志可直接引用子任务，必须在子任务之前删除。
        await conn.execute(
            f"DELETE FROM ticket_logs WHERE project_id=:project AND ({owned} OR subtask_id IN ({subtasks}))", keys)
        for table in ("artifacts", "ticket_commands", "llm_conversations"):
            await conn.execute(
                f"DELETE FROM {table} WHERE (project_id=:project OR project_id IS NULL) AND {owned}", keys)
        await conn.execute(f"DELETE FROM ticket_comments WHERE project_id=:project AND ticket_id IN ({tickets})", keys)
        for table in ("ticket_phase_status", "ticket_spec_versions", "subtasks"):
            await conn.execute(f"DELETE FROM {table} WHERE ticket_id IN ({tickets})", keys)
        await conn.execute(f"DELETE FROM tickets_fts WHERE project_id=:project AND ticket_id IN ({tickets})", keys)

        # 其他需求里的工单及项目缺陷仍可独立存在，只移除失效的引用。
        await conn.execute(f"UPDATE tickets SET parent_ticket_id=NULL WHERE project_id=:project "
                           f"AND parent_ticket_id IN ({tickets}) AND id NOT IN ({tickets})", keys)
        await conn.execute("UPDATE bugs SET requirement_id=NULL WHERE project_id=:project AND requirement_id=:req", keys)
        await conn.execute("DELETE FROM tickets WHERE project_id=:project AND requirement_id=:req", keys)
        await conn.execute("DELETE FROM requirements WHERE project_id=:project AND id=:req", keys)
    return True
