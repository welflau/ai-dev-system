"""用 /app、真实群聊路由和内存 SQLite 核对达到上限后的结论和失败提示。"""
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
FOLLOWUP = "三秒字幕已经通过儿童试读了吗？"
OPINION = "建议短句至少停留三秒，再安排试读。"
UNTESTED = "目前还没有儿童试读记录。"
CONCLUSION = "成员建议字幕至少停留三秒；是否足够，仍需儿童试读确认。"
OUT = Path(__file__).with_suffix("")


async def exercise(origin, store):
    async with group_page(origin) as page:
        group, field = page.locator("#groupChatMessages"), page.locator("#chatInput")
        cards = group.locator(".group-board-converge")
        notice = group.locator(".group-board-thought", has_text="未生成结论")

        # 通过公开 API 参数把上限设为一轮，不改服务端生成器或响应。
        async def cap(route):
            if route.request.method != "POST":
                return await route.fallback()
            body = dict(route.request.post_data_json, max_agent_rounds=1)
            await route.continue_(post_data=json.dumps(body, ensure_ascii=False).encode())

        await page.route(origin + PATH, cap)

        async def send():
            async with page.expect_response(lambda r: r.request.method == "POST" and urlsplit(r.url).path == PATH) as post:
                await page.locator("#chatSendBtn").click()
            response = await post.value
            assert response.ok
            return [(b.splitlines()[0][7:], json.loads(b.split("\ndata: ", 1)[1]))
                    for b in (await response.body()).decode().split("\n\n") if b.startswith("event: ")]

        async def check_status(expected):
            row = await store.fetch_one("SELECT last_status FROM chat_sessions WHERE id=?", (S,))
            assert row["last_status"] == expected

        await expect(page.locator("#groupBoardSidebar")).to_contain_text("确定片头字幕时长")
        await field.fill(REQUEST)
        await page.screenshot(path=str(OUT) + "_01_发送前.png", animations="disabled")
        events = await send()
        assert [k for k, _ in events][-3:] == ["converge_begin", "converge", "message_done"]
        assert [d["content"] for k, d in events if k == "agent_message"] == [OPINION]
        assert events[-1][1]["full_text"] == CONCLUSION
        await expect(cards).to_have_count(1)
        await expect(cards).to_contain_text(CONCLUSION)
        await expect(page.locator("#groupBoardSidebar")).not_to_contain_text(OPINION)
        await check_status("completed")
        await page.screenshot(path=str(OUT) + "_02_上限收尾.png", animations="disabled")

        await field.fill(FOLLOWUP)
        events = await send()
        assert [k for k, _ in events][-3:] == ["converge_begin", "error", "message_done"]
        assert events[-1][1]["full_text"] == ""
        await expect(notice).to_be_visible()
        await expect(cards).to_have_count(1)
        await check_status("incomplete")
        await page.reload(wait_until="domcontentloaded")
        await page.locator("#chatModeGroup").click()
        await expect(cards).to_have_count(1)
        await expect(cards).to_contain_text(CONCLUSION)
        await expect(notice).to_have_count(1)
        await expect(group.locator(".group-agent-msg .chat-msg-bubble", has_text=UNTESTED)).to_be_visible()
        await notice.scroll_into_view_if_needed()
        await page.screenshot(path=str(OUT) + "_03_刷新后.png", animations="disabled")
        print("Edge /app: capped public reply, empty completion, SQLite status and restored cards verified.")


async def main():
    action = ContextVar("model_action")

    async def chat_json(messages, **kwargs):
        stage = action.get()
        if stage == "group_board_pm_goal":
            return {"topic_relation": "continue"}
        if stage == "group_board_pm_decide":
            question = FOLLOWUP if FOLLOWUP in messages[0]["content"] else REQUEST
            return {"action": "ask", "targets": ["DevAgent"], "question": question}
        assert stage == "group_board_pm"
        return {"public_message": UNTESTED if messages[1]["content"] == FOLLOWUP else OPINION}

    async def close(messages, **kwargs):
        if messages[1]["content"] == FOLLOWUP:
            return "   "
        return CONCLUSION if OPINION in messages[0]["content"] else "尚未收到具体时长建议。"

    client = SimpleNamespace(chat_json=chat_json, chat=close)
    model = SimpleNamespace(llm_client=client, get_effective_llm_client=AsyncMock(return_value=client),
                            set_llm_context=lambda **kw: action.set(kw["action"]), clear_llm_context=lambda: None)
    store = Database(":memory:")
    await store.connect()
    try:
        with patch.object(db, "_db", store._db), patch.object(db, "_write_lock", store._write_lock), \
                patch.object(frontend_pages, "frontend_dir", ROOT / "frontend"), patch.dict(sys.modules, llm_client=model):
            await seed_project(store)
            await chat._save_chat_message(P, "user", "请讨论绘本片头的字幕。", session_id=S)
            board = chat._empty_board(S, P, "绘本片头")
            board["goal"] = {"goal": "确定片头字幕时长", "acceptance_criteria": ["字幕便于儿童阅读"]}
            await chat._save_blackboard(board)
            async with serve() as origin:
                if "--serve" in sys.argv:
                    print(origin + "/app", flush=True)
                    await asyncio.Event().wait()
                else:
                    await exercise(origin, store)
    finally:
        await store.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
