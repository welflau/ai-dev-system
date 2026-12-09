"""项目运行记录的读取接口。"""


async def for_ticket(store, ticket_id):
    return await store.fetch_all(
        "SELECT * FROM llm_conversations WHERE ticket_id = ? ORDER BY created_at DESC", (ticket_id,),
    )


async def for_requirement(store, requirement_id):
    return await store.fetch_all(
        "SELECT * FROM llm_conversations WHERE requirement_id = ? ORDER BY created_at DESC", (requirement_id,),
    )


async def requirement_totals(store, requirement_id):
    return await store.fetch_one(
        'SELECT COUNT(*) as count, SUM(input_tokens) as input_tokens, SUM(output_tokens) as '
        'output_tokens, SUM(duration_ms) as total_ms FROM llm_conversations WHERE requirement_id = ?',
        (requirement_id,),
    )
