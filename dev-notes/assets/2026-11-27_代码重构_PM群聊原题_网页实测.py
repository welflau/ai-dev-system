"""实际 /app 中检查主持人小结后仍围绕用户原题提问。--serve 供手动或内置浏览器验收。"""
import asyncio
import json
import sys
from contextvars import ContextVar
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import urlsplit

from playwright.async_api import expect
from 代码重构_群聊网页测试工具 import Database, P, PATH, ROOT, S, chat, db, frontend_pages, group_page, seed_project, serve

REQUEST = "字幕停留多久才够小朋友读完？"
SUMMARY = "开场先用远景交代地点。"
QUESTION = "请给出适合儿童阅读的字幕时长。"
ANSWER = "建议短句至少停留三秒，并用朗读校对。"
CONCLUSION = "片头字幕至少停留三秒，再用朗读确认。"
STALE = "维持原来的远景镜头。"
OUT = Path(__file__).with_suffix("")


async def exercise(origin, allow_reply):
    async with group_page(origin) as page:
        group = page.locator("#groupChatMessages")
        await expect(page.locator("#groupBoardSidebar")).to_contain_text("确定绘本片头节奏")
        await page.locator("#chatInput").fill(REQUEST)
        await page.screenshot(path=str(OUT) + "_01_发送前.png", animations="disabled")
        try:
            async with page.expect_response(lambda r: r.request.method == "POST" and urlsplit(r.url).path == PATH) as post:
                await page.locator("#chatSendBtn").click()
            response = await post.value
            await expect(group.locator(".group-board-summary")).to_contain_text(SUMMARY)
            await expect(group.locator(".group-board-thought", has_text=QUESTION)).to_be_visible()
            await expect(group.locator(".group-board-converge")).to_have_count(0)
            await page.screenshot(path=str(OUT) + "_02_小结后追问.png", animations="disabled")
        finally:
            allow_reply.set()

        await expect(group.locator(".group-board-converge")).to_contain_text(CONCLUSION)
        events = [(block.splitlines()[0][7:], json.loads(block.split("\ndata: ", 1)[1]))
                  for block in (await response.body()).decode().split("\n\n") if block.startswith("event: ")]
        assert [d["action"] for k, d in events if k == "pm_action"] == ["summarize", "ask", "conclude"]
        assert [d["content"] for k, d in events if k == "agent_message"] == [ANSWER]
        assert events[-1][0] == "message_done" and events[-1][1]["full_text"] == CONCLUSION
        await page.reload(wait_until="domcontentloaded")
        await page.locator("#chatModeGroup").click()
        await expect(group.locator(".group-agent-msg .chat-msg-bubble", has_text=ANSWER)).to_be_visible()
        await expect(group.locator(".group-board-converge", has_text=CONCLUSION)).to_be_visible()
        await expect(group).not_to_contain_text(STALE)
        await page.screenshot(path=str(OUT) + "_03_刷新后.png", animations="disabled")
        print("Edge /app: summary -> question -> member reply -> conclusion; reloaded messages verified.", flush=True)


async def main():
    serve_only = "--serve" in sys.argv
    allow_reply = asyncio.Event()
    if serve_only:
        allow_reply.set()
    action = ContextVar("model_action")
    decision_count = 0

    async def chat_json(messages, **kwargs):
        nonlocal decision_count
        stage = action.get()
        prompt = messages[0]["content"]
        if stage == "group_board_pm_goal":
            decision_count = 0
            return {"topic_relation": "continue"}
        if stage == "group_board_pm":
            await asyncio.wait_for(allow_reply.wait(), timeout=45)
            return {"public_message": ANSWER}
        assert stage == "group_board_pm_decide"
        decision_count += 1
        if decision_count == 1:
            return {"action": "summarize", "summary": SUMMARY}
        # 根据真实消息内容选下一步。若生成器提前移除用户问题，走旧结论，验收会失败。
        if REQUEST in prompt:
            if ANSWER in prompt:
                return {"action": "conclude", "conclusion": CONCLUSION}
            return {"action": "ask", "targets": ["DevAgent"], "question": QUESTION}
        return {"action": "conclude", "conclusion": STALE}

    client = SimpleNamespace(chat_json=chat_json)
    model = SimpleNamespace(llm_client=client, get_effective_llm_client=AsyncMock(return_value=client),
                            set_llm_context=lambda **kw: action.set(kw["action"]), clear_llm_context=lambda: None)
    store = Database(":memory:")
    await store.connect()
    try:
        with patch.object(db, "_db", store._db), patch.object(db, "_write_lock", store._write_lock), \
                patch.object(frontend_pages, "frontend_dir", ROOT / "frontend"), patch.dict(sys.modules, llm_client=model):
            await seed_project(store)
            await chat._save_chat_message(P, "user", "请先核对绘本片头的镜头和节奏。", session_id=S)
            board = chat._empty_board(S, P, "片头分镜")
            board["goal"] = {"goal": "确定绘本片头节奏", "acceptance_criteria": ["镜头交代地点", "字幕便于阅读"]}
            board["facts"] = [{"agent": "DevAgent", "content": "片头采用远景镜头"}]
            await chat._save_blackboard(board)
            async with serve() as origin:
                if serve_only:
                    print(origin + "/app", flush=True)
                    await asyncio.Event().wait()
                else:
                    await exercise(origin, allow_reply)
    finally:
        await store.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
