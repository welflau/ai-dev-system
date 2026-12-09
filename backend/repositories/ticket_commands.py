"""项目运行记录的读取接口。"""


async def for_ticket(store, ticket_id):
    return await store.fetch_all(
        "SELECT * FROM ticket_commands WHERE ticket_id = ? ORDER BY created_at, step_order", (ticket_id,),
    )


async def for_requirement(store, requirement_id):
    return await store.fetch_all(
        "SELECT * FROM ticket_commands WHERE requirement_id = ? ORDER BY created_at, step_order", (requirement_id,),
    )


async def get_record(store, record_id):
    return await store.fetch_one(
        "SELECT * FROM ticket_command_log WHERE id = ?", (record_id,),
    )


async def revert_evidence(store, pid, tid):
    return await store.fetch_all("SELECT command_type,command,created_at FROM ticket_commands WHERE project_id=? AND ticket_id=? "
                                 "ORDER BY created_at,rowid", (pid,tid))


async def add(store, fields):
    return await store.insert("ticket_commands", fields)
