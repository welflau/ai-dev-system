"""通过应用路由和合成的 SQLite 数据验证轨迹面板的返回合同。"""
from pathlib import Path

import aiosqlite
import httpx
import pytest
import pytest_asyncio

import main
from api import chat
from database import db

SEED = Path(__file__).with_name("fixtures") / "chat_session_trace.sql"
PROJECT = "/api/projects/alpha/chat/sessions"
GLOBAL = "/api/chat/sessions"
pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def sample(monkeypatch):
    async with aiosqlite.connect(":memory:") as conn:
        conn.row_factory = aiosqlite.Row
        await conn.executescript(SEED.read_text(encoding="utf8"))
        monkeypatch.setattr(db, "_db", conn)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
            yield client, conn


async def test_turns_keep_order_totals_and_orphans(sample):
    client, conn = sample
    await conn.execute("PRAGMA query_only=ON")
    r = await client.get(PROJECT + "/draft/trace")
    assert r.status_code == 200
    body = r.json()
    assert (body["session_id"], body["project_id"], body["title"]) == ("draft", "alpha", "分镜讨论")
    art, plan = body["turns"]
    assert [(t["turn_id"], t["started_at"]) for t in (art, plan)] == [("art", "09:01"), ("plan", "09:02")]
    assert [m["id"] for m in art["messages"]] == ["msg-1", "msg-2"]
    assert art["messages"][1]["thinking"] == ["核对镜头"] and art["messages"][1]["action"] == {"ok": True}
    assert [c["action"] for c in art["llm_calls"]] == ["chat_stream", "compact_history"]
    assert [c["tools"] for c in art["llm_calls"]] == [["outline"], []]
    assert (art["total_input_tokens"], art["total_output_tokens"], art["total_cost_usd"]) == (150, 20, 0.015802)
    assert [c["tool_name"] for c in art["tool_calls"]] == ["outline"]
    assert art["session_end"]["tool_name"] == "query_engine:done"
    assert plan["llm_calls"] == plan["tool_calls"] == [] and plan["session_end"] is None
    old, = body["orphan_messages"]
    assert (old["content"], old["thinking"], old["action"]) == ("早期备忘", [], None)


async def test_global_trace_and_legacy_python_entry(sample):
    client, _ = sample
    r = await client.get(GLOBAL + "/global/trace")
    assert r.status_code == 200
    body = r.json()
    assert body["project_id"] == "__global__" and body == await chat.get_session_trace("global")
    turn, = body["turns"]
    assert [c["id"] for c in turn["llm_calls"]] == ["global-llm"]
    assert [c["tool_name"] for c in turn["tool_calls"]] == ["calendar"]


@pytest.mark.parametrize("base,sid,owner", [(PROJECT, "empty", "alpha"), (GLOBAL, "g-empty", None)])
async def test_empty_and_missing_sessions(sample, base, sid, owner):
    client, _ = sample
    r = await client.get(f"{base}/{sid}/trace")
    assert r.status_code == 200 and r.json() == {
        "session_id": sid, "project_id": owner, "title": "", "turns": [], "orphan_messages": []}
    r = await client.get(f"{base}/missing/trace")
    assert r.status_code == 404 and r.json()["detail"] == "会话不存在"


async def test_session_owner_is_checked_before_loading_children(sample):
    from services.chat.session_trace import read_trace

    _, conn = sample
    statements = []
    await conn.set_trace_callback(statements.append)
    assert await read_trace("draft", owner=None) is None
    assert await read_trace("global", owner="alpha") is None
    assert not any("chat_messages" in s or "tool_audit_log" in s or "llm_conversations" in s for s in statements)


async def test_scoped_calls_and_unattributed_rows(sample):
    client, conn = sample
    await conn.executescript("""
        INSERT INTO chat_sessions VALUES ('design', 'beta', '另一份草案');
        INSERT INTO chat_messages (id,session_id,project_id,turn_id,created_at) VALUES
            ('design-msg','design','beta','art','08:00'), ('unrelated','draft','beta',NULL,'09:00');
        INSERT INTO llm_conversations (id,project_id,turn_id,input_tokens) VALUES
            ('design-llm','beta','art',99), ('no-tag',NULL,'art',99), ('single',NULL,'plan',8);
        INSERT INTO tool_audit_log (id,project_id,tool_name,turn_id) VALUES
            (4,'beta','design-tool','art'), (5,NULL,'no-tag','art'), (6,NULL,'schedule','plan');
        PRAGMA query_only=ON;
    """)
    r = await client.get(PROJECT + "/draft/trace")
    assert r.status_code == 200
    body = r.json()
    assert [m["id"] for m in body["orphan_messages"]] == ["old"]
    art, plan = body["turns"]
    assert (art["total_input_tokens"], [t["tool_name"] for t in art["tool_calls"]]) == (150, ["outline"])
    assert (plan["total_input_tokens"], [t["tool_name"] for t in plan["tool_calls"]]) == (8, ["schedule"])


async def test_reused_turn_in_same_project_keeps_messages_without_guessing_calls(sample):
    client, conn = sample
    await conn.execute("""INSERT INTO chat_messages (id,project_id,session_id,turn_id,created_at)
                          VALUES ('other-msg','alpha','empty','art','09:09')""")
    r = await client.get(PROJECT + "/draft/trace")
    assert r.status_code == 200
    art = next(t for t in r.json()["turns"] if t["turn_id"] == "art")
    assert [m["id"] for m in art["messages"]] == ["msg-1", "msg-2"]
    assert art["llm_calls"] == art["tool_calls"] == [] and art["session_end"] is None


async def test_info_counts_latest_user_turn_and_keeps_media_and_usage_in_scope(sample):
    client, conn = sample
    await conn.executescript("""
        INSERT INTO projects VALUES ('alpha', 'F:/work/demo');
        UPDATE chat_messages SET llm_model='demo-model', api_format='cli', cli_type='cursor' WHERE id='msg-2';
        UPDATE chat_messages SET created_at='09:07' WHERE id='msg-3';
        INSERT INTO ai_gen_tasks VALUES
            ('owned','alpha','draft','image','lightai','gemini','running','09:00','not in summary'),
            ('other-owner','beta','draft','image','lightai','gemini','done','09:01',''),
            ('other-session','alpha','empty','video','lightai','','done','09:02',''),
            ('global-owned',NULL,'global','video','lightai','kling','failed','09:03','');
        PRAGMA query_only=ON;
    """)
    response = await client.get(PROJECT + "/draft/info")
    assert response.status_code == 200
    data = response.json()
    assert (data["title"], data["directory"], data["model"], data["transport"]) == (
        "分镜讨论", "F:/work/demo", "demo-model", "cursor")
    assert data["context"] == {"messages": 4, "turns": 2, "last_input_tokens": 30}
    assert data["usage"]["turn"] == {"calls": 0, "input_tokens": None, "output_tokens": None, "estimated_cost_usd": None}
    assert data["usage"]["session"]["input_tokens"] == 150
    assert data["usage"]["session"]["output_tokens"] == 20
    assert data["media"] == [{"id": "owned", "kind": "image", "provider": "lightai", "engine": "gemini", "status": "running"}]
    assert (await client.get(GLOBAL + "/draft/info")).status_code == 404
    assert (await client.get(PROJECT + "/global/info")).status_code == 404
    global_info = (await client.get(GLOBAL + "/global/info")).json()
    assert global_info["usage"]["turn"]["input_tokens"] == 10
    assert global_info["usage"]["session"]["estimated_cost_usd"] is None
    assert [task["id"] for task in global_info["media"]] == ["global-owned"]
    empty = (await client.get(GLOBAL + "/g-empty/info")).json()
    assert empty["context"] == {"messages": 0, "turns": 0, "last_input_tokens": None}
    assert empty["usage"]["session"]["input_tokens"] is None
