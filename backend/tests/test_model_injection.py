"""Exercise model injection through application entry points, without a provider or CLI."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import database
import llm_client as production
from actions import get_action
from agent_registry import instantiate_agents
from agents.chat_assistant import ChatAssistantAgent
from llm import calls
from plugins.registry import create_action
from skills.executable_loader import ExecutableSkill
from skills.runner import SkillRunner


@pytest.mark.asyncio
async def test_independent_action_and_plugin_factories_need_no_model_host(monkeypatch):
    monkeypatch.setattr(calls, "_host", None)
    fake = SimpleNamespace(chat_json=AsyncMock(return_value={"tech_stack": "fixture"}))
    action = get_action("summarize_code", llm_client=fake)
    result = await action.run({"existing_files": ["app.py"]})
    assert result.data["project_summary"]["tech_stack"] == "fixture"
    fake.chat_json.assert_awaited_once()
    assert create_action("ue_test_gen", llm_client=fake).model_client is fake
    agents = instantiate_agents(llm_client=fake)
    chat = agents["ChatAssistant"]
    assert chat.model_client is fake and chat._actions
    assert all(action.model_client is fake for action in chat._actions.values())


@pytest.mark.asyncio
async def test_production_facade_routes_parallel_sessions_via_real_settings(tmp_path, monkeypatch):
    store = database.Database(str(tmp_path / "routing.db"))
    await store.connect()
    try:
        await store.init_tables()
        monkeypatch.setattr(database, "db", store)
        monkeypatch.setattr(production, "_agent_clients", {})
        for name in ("Writer", "Reader"):
            await store.execute(
                "INSERT INTO agent_llm_config(id,agent_type,api_format,model,updated_at) VALUES(?,?,?,?,?)",
                (name, name, "openai", name + "-model", "2026-11-27"),
            )
        both = asyncio.Barrier(2)

        async def complete(self, *_):
            await asyncio.wait_for(both.wait(), 5)
            ctx = production._llm_ctx
            return self.model, ctx.session_id, ctx.turn_id, calls.audit_identity().ticket_id

        monkeypatch.setattr(production.LLMClient, "_chat", complete)
        agent = ChatAssistantAgent()

        async def run(name):
            tid = name + "-ticket"
            production.append_ticket_live_stream(tid, "old")
            with calls.model_call_scope(agent_type=name, action="chat", ticket_id=tid,
                                        session_id=name, turn_id=name + "-turn"):
                assert production.get_ticket_live_stream(tid) == ""
                assert (await agent.query_model()).model == name + "-model"
                return await agent.model_client.chat([{"role": "user", "content": "sample"}])

        with calls.model_call_scope(agent_type="parent"):
            output = await asyncio.gather(run("Writer"), run("Reader"))
            assert calls.audit_identity().agent_type == "parent"
        assert output == [(n + "-model", n, n + "-turn", n + "-ticket") for n in ("Writer", "Reader")]
    finally:
        await store.disconnect()


@pytest.mark.asyncio
async def test_global_chat_supplies_tools_and_restores_outer_call_on_error():
    class Model:
        async def chat_with_tools(self, *, messages, tools, tool_executor, **kwargs):
            assert messages[-1]["content"] and tools and tool_executor
            assert calls.audit_identity().agent_type == "ChatAssistant"
            assert production._llm_ctx.session_id == "inner"
            raise LookupError("sample provider error")

    agent = ChatAssistantAgent(llm_client=Model())
    with calls.model_call_scope(agent_type="outer", session_id="outside"):
        with pytest.raises(LookupError, match="sample provider error"):
            await agent.chat_global("sample", None, [], [], session_id="inner")
        assert (calls.audit_identity().agent_type, production._llm_ctx.session_id) == ("outer", "outside")


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
async def test_skill_uses_public_round_stream_and_restores_io_in_same_task(tmp_path, cancel):
    started, release = asyncio.Event(), asyncio.Event()
    closed = []

    class Model:
        api_format, is_configured = "openai", True

        async def stream_tool_round(self, messages, tools, system, **options):
            assert any(tool["name"] == "done" for tool in tools)
            assert production._llm_ctx.skill_io["skill_id"] == "inner"
            started.set()
            try:
                await release.wait()
                yield {"type": "text_delta", "delta": "complete"}
                yield {"type": "stop", "stop_reason": "end_turn"}
            finally:
                closed.append(True)

    skill = ExecutableSkill(skill_id="inner", name="sample", description="", body="",
                            source_path=tmp_path / "SKILL.md", outputs={"root": "out"})
    runner = SkillRunner(skill, llm_client=Model())

    async def run():
        with calls.skill_io_scope(output_root="parent", skill_id="outer"):
            try:
                return await runner.execute({"repo_path": str(tmp_path)})
            finally:
                assert production._llm_ctx.skill_io["skill_id"] == "outer"

    task = asyncio.create_task(run())
    try:
        await asyncio.wait_for(started.wait(), 5)
        if cancel:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            release.set()
            assert (await task).message == "complete"
        assert closed == [True]
    finally:
        release.set()
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
