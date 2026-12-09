"""通过真实命令分发验证项目数据范围、会话费用、别名及聊天记录；不调用模型或 CLI。"""
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from api import commands
import database


@pytest_asyncio.fixture
async def cmd_store(monkeypatch):
    store = database.Database(":memory:")
    await store.connect()
    monkeypatch.setattr(database, "db", store)
    save = AsyncMock()
    monkeypatch.setattr(commands, "_save_chat_message", save)
    try:
        await store.execute("CREATE TABLE llm_conversations (session_id, cost_usd, created_at)")
        await store.execute("INSERT INTO llm_conversations VALUES ('S',1.25,'2026-01-01'),('X',9.0,'2026-01-02')")
        await store.execute("CREATE TABLE agent_memory (project_id,type,title,content,created_at)")
        for pid, title in [("P","项目笔记"), ("Q","另一个项目"), (None,"共用笔记")]:
            await store.execute("INSERT INTO agent_memory VALUES (?,'project_context',?,'说明','2026-01-01')", (pid,title))
        yield store, save
    finally:
        await store.disconnect()


@pytest.mark.asyncio
async def test_session_cost_and_chat_echo(cmd_store):
    _, save = cmd_store
    result = await commands.execute_global_command("cost", {"args": "--session", "session_id": "S"})
    assert result.success and result.output == "当前 session 费用：$1.2500"
    assert [(call.args[:2], call.kwargs["session_id"]) for call in save.await_args_list] == [
        (("__global__", "user"), "S"), (("__global__", "assistant"), "S")]
    assert save.await_args.kwargs["action"] == {"type":"slash_command", "command":"cost", "success":True}


@pytest.mark.asyncio
async def test_memory_command_includes_project_and_global_but_not_other_project(cmd_store):
    result = await commands.execute_project_command("P", "memory", {"args": "笔记"})
    assert result.success and "项目笔记" in result.output and "共用笔记" in result.output
    assert "另一个项目" not in result.output


@pytest.mark.asyncio
async def test_frontend_only_command_keeps_sse_payload_and_unknown_command_is_rejected(cmd_store):
    result = await commands.execute_global_command("compact", {"session_id": "S"})
    assert result.sse_events == [{"type": "compact_triggered", "session_id": "S"}]
    assert not (await commands.execute_global_command("no-such-command", {})).success


@pytest.mark.asyncio
async def test_tasks_and_todos_share_scoped_ticket_and_build_sources(cmd_store, monkeypatch):
    from services.commands import tasks
    store, _ = cmd_store
    monkeypatch.setattr(tasks, "agent_runtime_statuses", lambda: {})
    for sql in ("CREATE TABLE projects(id,name)",
                "CREATE TABLE tickets(id,title,status,assigned_agent,current_action,updated_at,created_at,project_id)",
                "CREATE TABLE ci_builds(id,project_id,build_type,status,created_at,raw_output_tail)"):
        await store.execute(sql)
    for pid, status in (("P", "pending"), ("Q", "in_progress")):
        await store.execute("INSERT INTO projects VALUES (?,?)", (pid, "项目" + pid))
        await store.execute("INSERT INTO tickets VALUES (?,?,?,NULL,NULL,'2026-01-01','2026-01-01',?)", ("t" + pid, pid, status, pid))
        await store.execute("INSERT INTO ci_builds VALUES (?,?,'ci','running','2026-01-01','')", ("b" + pid, pid))
    scoped = await commands.execute_project_command("P", "todos", {})
    assert scoped.success and {t["id"] for t in scoped.data["tasks"]} == {"tP", "bP"}
    all_projects = await commands.execute_global_command("tasks", {})
    assert {t["id"] for t in all_projects.data["tasks"]} == {"tP", "tQ", "bP", "bQ"}
