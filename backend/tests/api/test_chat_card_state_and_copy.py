"""卡片终态和由全局对话复制的项目创建记录。"""
import asyncio
import json
import sqlite3

import pytest
import pytest_asyncio
from fastapi import HTTPException

from api import chat
from database import Database


@pytest_asyncio.fixture
async def store(monkeypatch):
    db=Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        await db.insert("projects",dict(id="p",name="p",created_at="now",updated_at="now"))
        monkeypatch.setattr(chat,"db",db)
        yield db
    finally:
        await db.disconnect()


async def add(db, mid, pid, role="assistant", **extra):
    await db.insert("chat_messages",dict(id=mid, project_id=pid,role=role,content=mid,session_id="same",
                                        created_at="2026-11-27",**extra))


@pytest.mark.asyncio
async def test_conflicting_clicks_cannot_overwrite_the_winner(store):
    await add(store,"m","p",action_state="pending")
    outcomes=await asyncio.gather(*(chat.patch_message_action_state("p","m",chat.ActionStatePatchRequest(state=state))
                                    for state in ("cancelled","executed")),return_exceptions=True)
    success,=[o for o in outcomes if isinstance(o,dict)]
    conflict,=[o for o in outcomes if isinstance(o,HTTPException)]
    assert conflict.status_code==409
    assert (await store.fetch_one("SELECT action_state FROM chat_messages WHERE id='m'"))["action_state"]==success["state"]


@pytest.mark.asyncio
async def test_repeat_client_ack_preserves_server_result_and_other_project(store):
    await add(store,"m","p",action_state="executed",action_result='{"requirement_id":"server","at":"then"}')
    await chat.patch_message_action_state("p","m",chat.ActionStatePatchRequest(state="executed",result={"title":"display","at":"late"}))
    row=await store.fetch_one("SELECT action_result FROM chat_messages WHERE id='m'")
    assert json.loads(row["action_result"])=={"requirement_id":"server","at":"then","title":"display"}
    with pytest.raises(HTTPException) as e:
        await chat.patch_message_action_state("q","m",chat.ActionStatePatchRequest(state="pending"))
    assert e.value.status_code==404


@pytest.mark.asyncio
async def test_copy_preserves_card_decisions_and_counts_only_global_messages(store):
    await add(store,"first","__global__","user")
    await add(store,"last","__global__",action_type="confirm_requirement",action_state="executed",action_result='{"id":"r"}')
    await add(store,"other","p",action_state="pending")
    await chat._copy_global_session_to_project("same","p")
    session,=await store.fetch_all("SELECT id,message_count,last_active_at FROM chat_sessions WHERE project_id='p'")
    assert session["message_count"]==2 and session["last_active_at"]
    copied=await store.fetch_all("SELECT id,content,action_state,action_result FROM chat_messages WHERE session_id=? ORDER BY rowid",(session["id"],))
    assert [m["content"] for m in copied]==["first","last"] and copied[0]["id"]!="first"
    assert copied[1]["action_state"]=="executed" and json.loads(copied[1]["action_result"])=={"id":"r"}


@pytest.mark.asyncio
async def test_failed_session_copy_leaves_no_partial_history(store):
    await add(store,"first","__global__")
    await add(store,"last","__global__")
    await store.execute("CREATE TRIGGER deny_copy BEFORE INSERT ON chat_messages WHEN NEW.project_id='p' AND NEW.content='last' "
                        "BEGIN SELECT RAISE(ABORT,'copy'); END")
    with pytest.raises(sqlite3.IntegrityError,match="copy"):
        await chat._copy_global_session_to_project("same","p")
    assert not await store.fetch_all("SELECT id FROM chat_messages WHERE project_id='p'")
    assert not await store.fetch_all("SELECT id FROM chat_sessions WHERE project_id='p'")
