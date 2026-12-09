"""顶栏 LLM 状态、Agent 生效配置及其覆盖的持久化。"""
from repositories import agent_models as agent_models_repo
import database
import utils
from llm.public_config import model_config
from runtime_facade import registered_agents


def _cli_choices():
    from llm_client import _CLI_ADAPTERS, get_cli_model_options

    return {
        "cli_model_options": get_cli_model_options(),
        "cli_default_cmds": {name: adapter["default_cmd"] for name, adapter in _CLI_ADAPTERS.items()},
    }


def status_view():
    from llm_client import llm_client as client

    view = model_config(client)
    is_cli = view.api_format == "cli"
    cli_model = view.cli_model if is_cli else None
    return {
        "configured": client.is_configured,
        "api_format": view.api_format,
        "base_url": None if is_cli else view.base_url,
        "model": view.model,
        "display_model": view.display_model,
        "timeout": view.timeout,
        "max_retries": view.max_retries,
        "cli_type": view.cli_type if is_cli else None,
        "cli_cmd": view.cli_cmd if is_cli else None,
        "cli_model": cli_model,
        "cli_timeout": view.cli_timeout if is_cli else None,
        **_cli_choices(),
    }


def public_llm_fields(client, has_api_key: bool = False) -> dict:
    """返回编辑器允许展示的字段；凭据只以布尔标记表示。"""
    view = model_config(client)
    api_format = view.api_format
    model = view.model
    cli_model = view.cli_model
    return {
        "api_format": api_format,
        "base_url": view.base_url,
        "model": model,
        "display_model": view.display_model,
        "cli_type": view.cli_type,
        "cli_cmd": view.cli_cmd,
        "cli_model": cli_model,
        "cli_timeout": view.cli_timeout,
        "has_api_key": has_api_key,
    }


async def agent_config_view():
    from llm_client import LLMClient, get_agent_llm_config, llm_client

    agents = []
    for name in sorted(registered_agents(refresh=True)):
        override = await get_agent_llm_config(name)
        if override is None:
            effective = public_llm_fields(llm_client, has_api_key=bool(llm_client.api_key))
        else:
            effective = public_llm_fields(LLMClient(config=override), has_api_key=bool(override.get("api_key")))
        agents.append({"agent_type": name, "has_override": override is not None, "effective": effective})
    return {
        "agents": agents,
        "global": public_llm_fields(llm_client, has_api_key=bool(llm_client.api_key)),
        **_cli_choices(),
    }


async def save_agent_override(agent_type: str, body: dict) -> None:
    from llm_client import _invalidate_agent_client

    columns = ("api_format", "base_url", "api_key", "model", "cli_type", "cli_cmd", "cli_model")
    values = [(body.get(name) or "").strip() for name in columns]
    timeout = body.get("cli_timeout")
    # 空凭据在新行存为空串；更新时保留写入瞬间的已有值，不读出后再写回。
    await agent_models_repo.upsert(database.db, utils.generate_id("ALC"), agent_type, values,
                                   int(timeout) if timeout else None, utils.now_iso())
    _invalidate_agent_client(agent_type)


async def delete_agent_override(agent_type: str) -> None:
    from llm_client import _invalidate_agent_client

    await agent_models_repo.remove(database.db, agent_type)
    _invalidate_agent_client(agent_type)
