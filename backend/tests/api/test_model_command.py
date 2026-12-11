"""/model 命令在 Agent 覆盖配置下的显示与切换语义（agy 留空 = CLI 默认模型）。"""
import pytest

import database
from services.commands.usage import _cmd_model


@pytest.mark.asyncio
async def test_model_card_and_switch_with_agy_override(monkeypatch):
    """ChatAssistant 覆盖成 agy（cli_model 空 = agy 默认模型）时：
    卡片不能回退显示全局 cli_model（那是别的 CLI 的模型名）；
    切换模型只写覆盖行，全局 settings 不被写花。"""
    import llm_client as llm_client_module
    from config import settings
    from llm.public_config import model_config

    store = database.Database(":memory:")
    await store.connect()
    monkeypatch.setattr(database, "db", store)
    # agy 已在运行时缓存 → 跳过 fetch_cli_models 子进程；列表走内置
    monkeypatch.setattr(llm_client_module, "_CLI_MODEL_RUNTIME", {"agy": ["m1"]})
    # 无覆盖的全局卡片路径会触发 codebuddy 模型刷新，同样打桩
    async def _no_fetch(cli_type, cli_cmd=""):
        return {"ok": True, "models": [], "source": "live", "message": ""}
    monkeypatch.setattr(llm_client_module, "fetch_cli_models", _no_fetch)

    view = model_config(llm_client_module.llm_client)
    try:
        # 1) 无覆盖：卡片显示全局模型（原行为不变）
        card = await _cmd_model("", None, {})
        assert card.success and card.data["current_model"] == view.cli_model

        # 2) ChatAssistant 覆盖 agy、cli_model 留空：不回退全局模型名
        await store.execute(
            "CREATE TABLE agent_llm_config (agent_type TEXT, api_format TEXT, base_url TEXT,"
            " api_key TEXT, model TEXT, cli_type TEXT, cli_cmd TEXT, cli_model TEXT, cli_timeout INTEGER)")
        await store.execute(
            "INSERT INTO agent_llm_config VALUES ('ChatAssistant','cli',NULL,NULL,NULL,'agy','agy','',NULL)")
        agy_card = await _cmd_model("", None, {})
        assert agy_card.success and agy_card.data["cli_type"] == "agy"
        assert agy_card.data["current_model"] == ""
        assert view.cli_model and view.cli_model not in agy_card.output

        # 3) 切换模型：写覆盖行；全局 settings 保持原值
        global_before = settings.LLM_CLI_MODEL
        switched = await _cmd_model("gemini-4-hydrogen-high", None, {})
        assert switched.success and "agy 默认模型" in switched.output
        row = await store.fetch_one(
            "SELECT cli_model FROM agent_llm_config WHERE agent_type = 'ChatAssistant'")
        assert row["cli_model"] == "gemini-4-hydrogen-high"
        assert settings.LLM_CLI_MODEL == global_before
    finally:
        await store.disconnect()
