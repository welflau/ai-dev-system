"""会话费用统计。保留全局汇总、单会话以及按日明细的不同范围。"""


async def since(store, timestamp):
    return await store.fetch_one(
        "SELECT COALESCE(SUM(cost_usd),0) AS total FROM llm_conversations WHERE created_at >= ?", (timestamp,),
    )


async def for_session(store, session_id):
    return await store.fetch_one(
        "SELECT COALESCE(SUM(cost_usd),0) AS total FROM llm_conversations WHERE session_id = ?", (session_id,),
    )


async def daily(store, timestamp):
    return await store.fetch_all(
        "SELECT DATE(created_at) AS day, SUM(cost_usd) AS total, COUNT(*) AS calls FROM llm_conversations "
        "WHERE created_at >= ? GROUP BY DATE(created_at) ORDER BY day DESC", (timestamp,),
    )


async def trend(store, timestamp):
    return await store.fetch_all(
        "SELECT DATE(created_at) AS day, COALESCE(SUM(cost_usd),0) AS total FROM llm_conversations "
        "WHERE created_at >= ? GROUP BY DATE(created_at) ORDER BY day DESC LIMIT 7", (timestamp,),
    )


async def cost_since(store, timestamp):
    return await store.fetch_one(
        'SELECT COALESCE(SUM(cost_usd), 0) as total FROM llm_conversations WHERE created_at >= ?',
        (timestamp,),
    )
