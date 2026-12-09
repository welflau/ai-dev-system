"""按 Agent 读取模型配置覆盖，空字段使用全局默认。"""
import logging
from typing import Any, Dict, Optional

import database
from llm.cli.adapters import saved_agy_cli_values

logger = logging.getLogger("llm")


async def read_agent_config(agent_type: str, defaults) -> Optional[Dict[str, Any]]:
    """查 agent_llm_config 表；无覆盖返回 None。字段缺省回填全局 settings，得到完整配置。"""
    if not agent_type:
        return None
    try:
        row = await database.db.fetch_one(
            "SELECT api_format, base_url, api_key, model, cli_type, cli_cmd, cli_model, cli_timeout "
            "FROM agent_llm_config WHERE agent_type = ?",
            (agent_type,),
        )
    except Exception as e:
        logger.debug("查 agent_llm_config 失败（忽略，回退全局）: %s", e)
        return None
    if not row:
        return None

    def _or(row_val, default):
        v = row.get(row_val)
        return default if v in (None, "") else v

    cli_type = _or("cli_type", defaults.LLM_CLI_TYPE)
    switched_to_agy = cli_type == "agy" and defaults.LLM_CLI_TYPE != "agy"
    cli_cmd = _or("cli_cmd", "agy" if switched_to_agy else defaults.LLM_CLI_CMD)
    cli_model = _or("cli_model", "" if switched_to_agy else defaults.LLM_CLI_MODEL)
    if cli_type == "agy":
        cli_cmd, cli_model = saved_agy_cli_values(cli_cmd, cli_model)
    return {
        "api_format": _or("api_format", defaults.LLM_API_FORMAT),
        "base_url": _or("base_url", defaults.LLM_BASE_URL),
        "api_key": _or("api_key", defaults.LLM_API_KEY),
        "model": _or("model", defaults.LLM_MODEL),
        "cli_type": cli_type,
        "cli_cmd": cli_cmd,
        "cli_model": cli_model if cli_type == "agy" else cli_model or defaults.LLM_MODEL,
        "cli_timeout": row.get("cli_timeout") or defaults.LLM_CLI_TIMEOUT,
        "timeout": defaults.LLM_TIMEOUT,
        "max_retries": defaults.LLM_MAX_RETRIES,
    }
