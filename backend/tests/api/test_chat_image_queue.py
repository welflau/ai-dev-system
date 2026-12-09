"""只操作临时队列表，不启动生图工作器或调用供应商。"""
import asyncio
import json
import sqlite3
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import HTTPException

import ai_gen_tasks
import image_processor
from api import chat, image_gen
from database import Database


@pytest_asyncio.fixture
async def env(monkeypatch):
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        for pid in ("p","q"):
            await db.insert("projects", dict(id=pid,name=pid,created_at="now",updated_at="now"))
            await db.insert("chat_messages", dict(id=pid,project_id=pid,role="assistant",content="草稿",session_id="s",
                            action_type="generate_image",action_state="pending",created_at="now"))
        task = AsyncMock()
        monkeypatch.setattr(ai_gen_tasks,"record_task",task)
        monkeypatch.setattr(image_processor,"db",db)
        monkeypatch.setattr(chat,"db",db)
        monkeypatch.setattr(image_gen,"db",db)
        yield db, task
    finally:
        await db.disconnect()


def confirm(**kw):
    return chat.ConfirmGenerateImageRequest(prompt="占位", engine="test", **kw)


@pytest.mark.asyncio
async def test_card_double_click_returns_same_durable_tag(env):
    db, task = env
    res = await asyncio.gather(*(chat.confirm_generate_image("p", confirm(message_id="p", session_id="s")) for _ in range(2)))
    assert res[0] == res[1]
    (row,) = (await image_gen.list_image_requests("p"))["requests"]
    assert row == await image_gen.get_image_request(row["id"])
    assert (row["callback_tag"],row["session_id"],row["message_id"]) == (res[0]["tag"],"s","p")
    assert (await image_gen.list_image_requests("q"))["requests"] == []
    assert json.loads((await db.fetch_one("SELECT action_result FROM chat_messages WHERE id='p'"))["action_result"])["tag"] == res[0]["tag"]
    task.assert_awaited_once()


@pytest.mark.asyncio
async def test_wrong_owner_wrong_session_and_cancelled_card_do_not_queue(env):
    db, task = env
    await db.execute("UPDATE chat_messages SET action_state='cancelled' WHERE id='p'")
    for mid,sid,code in [("q","s",404),("p","other",404),("p","s",409)]:
        with pytest.raises(HTTPException) as error:
            await chat.confirm_generate_image("p", confirm(message_id=mid, session_id=sid))
        assert error.value.status_code == code
    assert not await db.fetch_all("SELECT id FROM image_requests")
    task.assert_not_called()


@pytest.mark.asyncio
async def test_card_write_failure_rolls_back_queue_and_task(env):
    db, task = env
    await db.execute("CREATE TRIGGER deny BEFORE UPDATE ON chat_messages BEGIN SELECT RAISE(ABORT,'deny'); END")
    with pytest.raises(sqlite3.IntegrityError, match="deny"):
        await chat.confirm_generate_image("p", confirm(message_id="p"))
    assert not await db.fetch_all("SELECT id FROM image_requests")
    task.assert_not_called()
    await chat.confirm_generate_image("p", confirm())
    assert len((await image_gen.list_image_requests())["requests"]) == 1
    task.assert_awaited_once()


@pytest.mark.asyncio
async def test_chat_bug_cannot_link_another_projects_requirement(env):
    db, _ = env
    await db.insert("requirements", dict(id="r",project_id="q",title="R",description="D",created_at="now",updated_at="now"))
    req = chat.ConfirmBugRequest(title="回归",requirement_id="r",images=["/pic"])
    with pytest.raises(HTTPException) as err:
        await chat.confirm_create_bug("p", req)
    assert err.value.status_code == 404 and not await db.fetch_all("SELECT id FROM bugs")
    result = await chat.confirm_create_bug("q", req)
    assert result["bug"]["description"] == "\n\n![截图 1](/pic)"
    assert result["bug"]["id"] == result["bug_id"]
