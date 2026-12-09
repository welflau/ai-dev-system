"""Data access for agent_models."""


async def remove(store, agent_type):
    return await store.execute(
        'DELETE FROM agent_llm_config WHERE agent_type = ?',
        (agent_type,),
    )


async def update_chat_cli_model(store, model):
    return await store.execute(
        "UPDATE agent_llm_config SET cli_model = ? WHERE agent_type = 'ChatAssistant'",
        (model,),
    )


async def update_chat_model(store, model):
    return await store.execute(
        "UPDATE agent_llm_config SET model = ? WHERE agent_type = 'ChatAssistant'",
        (model,),
    )


async def upsert(store, record_id, agent_type, values, timeout, timestamp):
    return await store.execute(
        """INSERT INTO agent_llm_config
           (id, agent_type, api_format, base_url, api_key, model, cli_type, cli_cmd, cli_model, cli_timeout, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(agent_type) DO UPDATE SET
               api_format=excluded.api_format, base_url=excluded.base_url,
               api_key=COALESCE(NULLIF(excluded.api_key, ''), agent_llm_config.api_key),
               model=excluded.model, cli_type=excluded.cli_type, cli_cmd=excluded.cli_cmd,
               cli_model=excluded.cli_model, cli_timeout=excluded.cli_timeout, updated_at=excluded.updated_at""",
        (record_id, agent_type, *values, timeout, timestamp),
    )
