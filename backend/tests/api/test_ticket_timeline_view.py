"""以实际工单记录检查时间轴、对话锚点及命令详情链接。"""
import json

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from api import tickets
from database import Database
import database

pytestmark = pytest.mark.asyncio
STAMP = "2026-11-26T03:00:00Z"


@pytest_asyncio.fixture
async def store(tmp_path, monkeypatch):
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        monkeypatch.setattr(tickets, "db", db)
        monkeypatch.setattr(database, "db", db)
        await db.insert("projects", dict(id="p", name="P", git_repo_path=str(tmp_path), created_at=STAMP, updated_at=STAMP))
        await db.insert("requirements", dict(id="r", project_id="p", title="R", description="", created_at=STAMP, updated_at=STAMP))
        for tid in ("t", "other"):
            await db.insert("tickets", dict(id=tid, requirement_id="r", project_id="p", title="T", created_at=STAMP, updated_at=STAMP))
        yield db
    finally:
        await db.disconnect()


async def log(db, key, action, stamp, detail=None):
    await db.insert("ticket_logs", dict(id=key, ticket_id="t", project_id="p", action=action,
                                       detail=json.dumps(detail or {}), created_at=stamp))


async def test_chronology_and_conversation_link_use_instants(store):
    await log(store, "call", "llm_call", "2026-11-26T11:00:01+08:00")
    await log(store, "finish", "complete", "2026-11-26T03:00:04Z")
    for key, stamp in (("nearest", STAMP), ("later", "2026-11-26T04:00:00Z"), ("bad", "unavailable")):
        await store.insert("llm_conversations", dict(id=key, project_id="p", ticket_id="t", messages="[]", created_at=stamp))
    result = await tickets.get_ticket_timeline("t")
    assert [item["id"] for item in result["timeline"]] == ["call", "finish"]
    assert result["timeline"][0]["_chat_anchor"] == "nearest_resp"


async def test_old_preview_actions_follow_the_workbench_origin_without_rewriting_logs(store):
    path = "/api/projects/p/preview/dev/index.html?v=2#play"
    recorded = {"legacy": "http://localhost:8001" + path, "relative": path,
                "ipv6": "http://[::1]:8001" + path, "external": "https://example.com" + path,
                "separate_server": "http://localhost:9100/game/index.html"}
    for key, url in recorded.items():
        await log(store, key, "complete", STAMP, {"preview_url": url})
        await store.execute("UPDATE ticket_logs SET agent_type='DeployAgent' WHERE id=?", (key,))
    app = FastAPI()
    app.include_router(tickets.router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://workbench:8010") as client:
        resp = await client.get("/api/tickets/t/timeline")
        resp.raise_for_status()
    for row in resp.json()["timeline"]:
        key = row["id"]
        expected = recorded[key] if key in ("external", "separate_server") else "http://workbench:8010" + path
        assert row["_preview_url"] == expected
        assert json.loads(row["detail"])["preview_url"] == recorded[key]


async def test_command_link_only_points_to_a_record_owned_by_this_ticket(store):
    for key, ticket in (("TCMD-own", "t"), ("TCMD-other", "other")):
        await store.insert("ticket_command_log", dict(id=key, ticket_id=ticket, project_id="p", source="cli",
                                                       command="sample", tool="sample", created_at=STAMP))
    for key, ref in (("own", "TCMD-own"), ("other", "TCMD-other"), ("absent", "TCMD-missing")):
        await log(store, key, "command_run", STAMP, {"task_id": ref})
    rows = (await tickets.get_ticket_timeline("t"))["timeline"]
    assert {i["id"]: i.get("_task_ref") for i in rows} == {"own": "TCMD-own", "other": None, "absent": None}


async def test_pending_card_is_not_lost_behind_other_tickets(store):
    async def card(i, data):
        await store.insert("chat_messages", dict(id=f"m{i}", project_id="p", role="assistant", content="卡片",
                          action_type="confirm_video_gate", action_data=data, action_state="pending", created_at=f"{i:03}"))
    await card(0, json.dumps({"ticket_id": "t", "title": "最早的试片确认"}))
    for i in range(1, 32):
        await card(i, json.dumps({"ticket_id": "other"}))
    await card(32, "旧的损坏记录")
    gate = await tickets.load_ticket_pending_gate("p", "t")
    assert gate is not None and gate["_message_id"] == "m0"
