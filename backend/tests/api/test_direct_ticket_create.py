"""直接建单创建需求桶、工单和审计后才能通知或提升素材。"""
import asyncio
import sqlite3
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from fastapi import HTTPException
from api import tickets
from database import Database
from materials.registry import material_registry
from models import DirectTicketCreate


@pytest_asyncio.fixture
async def workspace(monkeypatch):
    store = Database(":memory:")
    await store.connect()
    try:
        await store.init_tables()
        for pid in ("p", "q"):
            await store.insert("projects", dict(id=pid, name=pid, created_at="now", updated_at="now"))
        monkeypatch.setattr(tickets, "db", store)
        monkeypatch.setattr(tickets, "_post_create_layer_hooks", AsyncMock())
        monkeypatch.setattr(tickets.event_manager, "publish_to_project", AsyncMock())
        monkeypatch.setattr(material_registry, "markdown_links", AsyncMock(return_value="（素材）"))
        monkeypatch.setattr(material_registry, "mark_promoted", AsyncMock())
        yield store
    finally:
        await asyncio.sleep(0)
        await store.disconnect()


def draft(**fields):
    return DirectTicketCreate(title="独立任务", auto_start=False, start_from="architecture_done", **fields)


@pytest.mark.asyncio
async def test_concurrent_first_tickets_share_standalone_requirement(workspace):
    results = await asyncio.gather(*(tickets.create_direct_ticket("p", draft()) for _ in range(3)))
    assert len({x["ticket_id"] for x in results}) == 3
    assert len({x["requirement_id"] for x in results}) == 1
    assert (await workspace.fetch_one("SELECT COUNT(*) AS count FROM requirements"))["count"] == 1
    assert (await workspace.fetch_one("SELECT COUNT(*) AS count FROM ticket_logs WHERE action='create'"))["count"] == 3


@pytest.mark.asyncio
async def test_failed_create_audit_rolls_back_card_ticket_and_bucket(workspace):
    await workspace.insert("chat_messages", dict(id="card", project_id="p", role="assistant", content="draft",
                           created_at="now", action_type="confirm_direct_ticket", action_state="pending"))
    await workspace.execute("CREATE TRIGGER deny_audit BEFORE INSERT ON ticket_logs BEGIN SELECT RAISE(ABORT,'audit'); END")
    with pytest.raises(sqlite3.IntegrityError, match="audit"):
        await tickets.create_direct_ticket("p", draft(source_message_id="card", material_ids=["m"]))
    assert not await workspace.fetch_all("SELECT id FROM tickets")
    assert not await workspace.fetch_all("SELECT id FROM requirements")
    assert await workspace.fetch_one("SELECT action_state FROM chat_messages") == {"action_state":"pending"}
    material_registry.mark_promoted.assert_not_awaited()
    tickets.event_manager.publish_to_project.assert_not_awaited()


@pytest.mark.asyncio
async def test_other_projects_draft_is_neither_changed_nor_used_as_source(workspace):
    await workspace.insert("chat_messages", dict(id="card-q", project_id="q", role="assistant", content="other",
                           created_at="now", action_type="confirm_direct_ticket", action_state="pending"))
    result = await tickets.create_direct_ticket("p", draft(source_message_id="card-q"))
    assert await workspace.fetch_one("SELECT action_state FROM chat_messages") == {"action_state":"pending"}
    assert (await workspace.fetch_one("SELECT source_message_id FROM tickets WHERE id=?", (result["ticket_id"],)))["source_message_id"] is None


async def message(store, mid, *, pid="p", session="s", card=True):
    await store.insert("chat_messages", dict(id=mid, session_id=session, project_id=pid, role="assistant" if card else "user",
                       content="正文", created_at="now", action_type="confirm_direct_ticket" if card else None,
                       action_data='{"title":"独立任务"}', action_state="pending" if card else None))


@pytest.mark.asyncio
async def test_double_click_consumes_one_draft_and_creates_only_one_ticket(workspace):
    await message(workspace, "draft")
    results = await asyncio.gather(*(tickets.create_direct_ticket("p", draft(source_message_id="draft")) for _ in range(2)),
                                   return_exceptions=True)
    assert sum(isinstance(r, HTTPException) and r.status_code == 409 for r in results) == 1
    assert len(await workspace.fetch_all("SELECT id FROM tickets")) == 1


@pytest.mark.asyncio
async def test_title_fallback_uses_matching_session_not_other_sessions_newer_card(workspace):
    await message(workspace, "first", session="local")
    await message(workspace, "other", session="other")
    await tickets.create_direct_ticket("p", draft(source_session_id="local"))
    assert await workspace.fetch_one("SELECT source_message_id,source_session_id FROM tickets") == {
        "source_message_id":"first","source_session_id":"local"}
    assert await workspace.fetch_one("SELECT action_state FROM chat_messages WHERE id='other'") == {"action_state":"pending"}


@pytest.mark.asyncio
async def test_user_message_is_a_source_without_changing_action_state(workspace):
    await message(workspace, "user", card=False)
    await tickets.create_direct_ticket("p", draft(source_message_id="user", source_session_id="incorrect"))
    assert await workspace.fetch_one("SELECT source_message_id,source_session_id FROM tickets") == {
        "source_message_id":"user","source_session_id":"s"}
    assert await workspace.fetch_one("SELECT action_state FROM chat_messages") == {"action_state":None}


@pytest.mark.asyncio
async def test_old_foreign_reference_never_discloses_source_in_drawer(workspace, monkeypatch):
    await message(workspace, "private", pid="q")
    result = await tickets.create_direct_ticket("p", draft())
    await workspace.execute("UPDATE tickets SET source_message_id='private',source_session_id='foreign'")
    monkeypatch.setattr(tickets,"load_ticket_pending_gate",AsyncMock(return_value=None))
    detail = await tickets.get_ticket("p", result["ticket_id"])
    assert detail["source_message"] is detail["source_message_id"] is detail["source_session_id"] is None
