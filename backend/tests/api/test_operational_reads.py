"""使用真实迁移后的表验证队列、会话用量、Hook 统计和构建日志回退。"""
import pytest
import pytest_asyncio
from fastapi import HTTPException

from api import ci, hooks
from database import Database
from repositories import build_logs, chat_recording, tickets


@pytest_asyncio.fixture
async def store(monkeypatch):
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        for pid in ["p","q"]:
            await db.insert("projects",dict(id=pid,name=pid,created_at="now",updated_at="now"))
            await db.insert("requirements",dict(id=pid,project_id=pid,title=pid,description=pid,created_at="now",updated_at="now"))
            await db.insert("tickets",dict(id=pid,requirement_id=pid,project_id=pid,title=pid,
                            priority=1 if pid=="p" else 2,created_at="now",updated_at="now"))
        monkeypatch.setattr(ci, "db", db)
        monkeypatch.setattr(hooks, "db", db)
        yield db
    finally:
        await db.disconnect()


@pytest.mark.asyncio
async def test_empty_processing_set_still_shows_actionable_queue(store):
    for states, busy, expected in [(["pending"],[],["p","q"]),(["pending"],["p"],["q"]),([],[],[])]:
        assert [r["id"] for r in await tickets.pending_for_dispatch(store, states, busy)] == expected


@pytest.mark.asyncio
async def test_actual_conversation_turn_and_scope_determine_last_tokens(store):
    for i,(pid,sid,tid) in enumerate([("p","s","a"),("q","s","a"),("p","other","b")],1):
        await store.insert("chat_messages",dict(id=str(i),role="user",project_id=pid,session_id=sid,turn_id=tid,
                           content="test",created_at="now"))
        await store.insert("llm_conversations",dict(id=str(i),project_id=pid,turn_id=tid,messages="[]",input_tokens=i,
                           output_tokens=4,created_at=str(i)))
    assert await chat_recording.last_call_tokens(store,"p","s") == {"input_tokens":1,"output_tokens":4}
    assert await chat_recording.last_call_tokens(store,"q","s") == {"input_tokens":2,"output_tokens":4}
    assert await chat_recording.last_call_tokens(store,None,"s") is None


@pytest.mark.asyncio
async def test_empty_tool_statistics_and_global_log_scope(store):
    assert (await hooks.hooks_status())["today_errors"] == 0
    from utils import now_iso
    for pid in [None, "p"]:
        await store.insert("tool_audit_log",dict(project_id=pid,tool_name="Read",duration_ms=21,success=0,
                           created_at=now_iso(),error_msg="测试错误"))
    summary = await hooks.hooks_stats()
    assert summary["total_calls"] == 2 and summary["by_tool"][0]["errors"] == 2
    logs = await hooks.get_global_chat_logs()
    assert [r["level"] for r in logs["logs"]] == ["error"]


@pytest.mark.asyncio
async def test_full_log_must_match_build_and_uses_tail_when_file_is_gone(store, tmp_path,monkeypatch):
    monkeypatch.setattr(build_logs,"LOG_ROOT",tmp_path)
    file = tmp_path / "build.log"
    file.write_text("完整", encoding="utf8")
    await store.insert("ci_builds",dict(id="build",project_id="p",build_type="test",branch="b",created_at="now",
                       log_file_path=str(file),raw_output_tail="尾部"))
    assert (await ci.get_build_full_log("p","build")).body.decode() == "完整"
    with pytest.raises(HTTPException):
        await ci.get_build_full_log("q","build")
    other = tmp_path / "other.log"
    other.write_text("其他构建",encoding="utf8")
    await store.execute("UPDATE ci_builds SET log_file_path=?",(str(other),))
    assert (await ci.get_build_full_log("p","build")).body.decode() == "尾部"
