"""派单时随状态写入的附属字段；仓储不改变 SOP 规则。"""
async def reserve_run(store, project_id, ticket_id, expected, old_run, run_id):
    """没有中间态的规则只预订批次，不制造状态变更或日志。"""
    return await store.update("tickets", {"active_run_id": run_id},
                              "id=? AND project_id=? AND status=? AND active_run_id IS ?",
                              (ticket_id, project_id, expected, old_run)) == 1


async def assign(conn, timestamp, *, ticket_id, agent, owner, run_id):
    await conn.execute("UPDATE tickets SET active_run_id=?, assigned_agent=?, current_owner=?, "
                       "started_at=COALESCE(NULLIF(started_at,''),?) WHERE id=?",
                       (run_id, agent, owner, timestamp, ticket_id))


async def skip(conn, timestamp, *, ticket_id, agent):
    await conn.execute("UPDATE tickets SET assigned_agent=? WHERE id=?", (agent, ticket_id))
