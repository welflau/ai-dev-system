"""项目对话只展示摘要和嵌套回复；打开单张工单后显示完整正文、事件和独立回复。"""
import json

import pytest
import pytest_asyncio
from fastapi import HTTPException

from api import chat
from database import Database

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def store(monkeypatch):
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        monkeypatch.setattr(chat, "db", db)
        date = "2026-11-27T01:01:00"
        dates = {"created_at": date, "updated_at": date}
        for pid in ("p", "other"):
            await db.insert("projects", dict(id=pid, name=pid, **dates))
            await db.insert("requirements", dict(id="r"+pid, project_id=pid, title="R", description="", **dates))
            await db.insert("tickets", dict(id="t"+pid, requirement_id="r"+pid, project_id=pid, title=pid, **dates))
        content = [
            {"role":"assistant", "content":[{"type":"thinking","thinking":"想"*1500},
             {"type":"tool_use","name":"read_files","input":{"paths":["a","b"]},"id":"tool"}]},
            {"role":"user","content":[{"type":"tool_result","tool_use_id":"tool","content":"旧工具输出"}]},
            {"role":"user","content":"问题"},
        ]
        await db.insert("llm_conversations", dict(id="conv", ticket_id="tp", project_id="p", agent_type="Test",
                        action="analyze", messages=json.dumps(content), response="答"*4200, created_at=date))
        for lid, action, detail in (("log", "complete", {"message":"完成","file_paths":["a"]}),
                                    ("tool", "react_tool", {"tool":"scan","output_summary":"本分钟工具日志"})):
            await db.insert("ticket_logs", dict(id=lid, project_id="p", ticket_id="tp", action=action,
                            detail=json.dumps(detail), created_at=date))
        for cid, parent, author in (("human", None, "human"), ("reply", "human", "agent")):
            await db.insert("ticket_comments", dict(id=cid, project_id="p", ticket_id="tp", author=author,
                author_type=author, content=cid, reply_to_comment_id=parent, created_at=date))
        yield db
    finally:
        await db.disconnect()


async def test_project_summary_and_ticket_detail_preserve_distinct_contracts(store):
    summary = await chat.get_all_ticket_conversations("p")
    ticket, = summary["tickets"]
    rows = ticket["messages"]
    assert (ticket["id"], summary["total_messages"]) == ("tp", 4)
    assert [r["id"] for r in rows] == ["conv", "conv_resp", "log", "human"]
    assert rows[0]["content"] == "问题"
    assert (len(rows[1]["content"]), len(rows[1]["thinking_text"])) == (4000, 1200)
    assert rows[1]["thinking_steps"] == [{"tool":"read_files","args_hint":"a, b","summary":"旧工具输出"}]
    assert [r["id"] for r in rows[3]["replies"]] == ["reply"]
    detail = await chat.get_ticket_conversations("p", "tp")
    by_id = {r["id"]: r for r in detail["messages"]}
    assert detail["total"] == 1 and "type" not in by_id["conv"]
    assert (len(by_id["conv_resp"]["content"]), len(by_id["conv_resp"]["thinking_text"])) == (4200, 1500)
    assert by_id["conv_resp"]["thinking_steps"][0]["summary"] == "本分钟工具日志"
    assert by_id["log"]["files"] == ["a"] and by_id["reply"]["role"] == "assistant"
    with pytest.raises(HTTPException) as err:
        await chat.get_ticket_conversations("other", "tp")
    assert err.value.status_code == 404


async def test_project_summary_is_bounded_detail_is_complete_and_prefers_saved_tools(store):
    tools = [{"tool":str(i)} for i in range(20)]
    await store.update("llm_conversations", {"tools_json":json.dumps(tools)}, "id=?", ("conv",))
    preview = (await chat.get_all_ticket_conversations("p"))["tickets"][0]["messages"][1]
    assert preview["thinking_steps"] == tools[:15]
    for i in range(52):
        await store.insert("ticket_comments", dict(id=str(i), project_id="p", ticket_id="tp",
            author="human", content="后续", created_at=f"2026-11-28T00:{i:02d}"))
    summary = await chat.get_all_ticket_conversations("p")
    assert summary["total_messages"] == 50
    assert [r["id"] for r in summary["tickets"][0]["messages"]] == [str(i) for i in range(2, 52)]
    detail = await chat.get_ticket_conversations("p", "tp")
    assert detail["messages"][1]["thinking_steps"] == tools
    assert len(detail["messages"]) > 52


async def test_both_feeds_resolve_exact_retry_and_refuse_ambiguous_legacy_calls(store):
    stage = "director_batch_gen_in_progress"
    action = "skill_director_batch_gen"

    async def log(id_, minute, kind, src, dst, payload):
        await store.insert("ticket_logs", dict(id=id_, project_id="p", ticket_id="tp", agent_type="SkillAgent",
            action=kind, from_status=src, to_status=dst, detail=json.dumps(payload), created_at=f"2026-11-28T10:{minute}:00"))

    async def reply(id_, minute, run_id=None):
        await store.insert("llm_conversations",dict(id=id_, project_id="p",ticket_id="tp",agent_type="SkillAgent",
            action=action, messages="[]", response="ok",dispatch_run_id=run_id,
            started_at=f"2026-11-28T10:{minute}:01", created_at=f"2026-11-28T10:{minute}:30"))

    async def assignments():
        d = (await chat.get_ticket_conversations("p","tp"))["messages"]
        p = (await chat.get_all_ticket_conversations("p"))["tickets"][0]["messages"]
        def groups(rows): return {m["id"]:m["assignments"] for m in rows if m.get("assignments")}
        assert groups(d)==groups(p)
        return groups(d)

    await log("first","02","assign","pending",stage,{})
    await reply("legacy","03")
    await log("end1","04","blocked",stage,"blocked",{"action":action})
    await store.update("tickets", {"status":"blocked"}, "id=?", ("tp",))
    assert (await assignments())["legacy_resp"][0]["log_id"] == "first"
    await log("second","05","assign","blocked",stage,{"dispatch_run_id":"run-2","task_action":action})
    await reply("valid","06","run-2")
    await reply("wrong","06","run-1")
    await store.update("tickets", {"status":stage,"active_run_id":"run-2"}, "id=?", ("tp",))
    assert set(await assignments())=={"valid_resp"}
    assert (await assignments())["valid_resp"][0]["state"]=="running"
    await log("end2","07","blocked",stage,"blocked",{"dispatch_run_id":"run-2","action":action})
    await store.update("tickets", {"status":"blocked","active_run_id":None}, "id=?", ("tp",))
    assert (await assignments())["valid_resp"] == [dict(ticket_id="tp", log_id="second", agent="SkillAgent", action=action, state="blocked")]
    await log("resume","09","unblock","blocked","pending",{})
    assert (await assignments())["valid_resp"][0]["state"]=="past_blocked"
