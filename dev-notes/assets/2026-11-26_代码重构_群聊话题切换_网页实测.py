"""在真实群聊网页中验证恢复旧话题。"""
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import urlsplit

from playwright.async_api import expect
from 代码重构_群聊网页测试工具 import Database, P, PATH, ROOT, S, chat, db, frontend_pages, group_page, seed_project, serve

TARGET, CURRENT = "开场分镜", "片尾配色"
TITLES = ["片名字体", "街景透视", "对白节奏", TARGET, "场景转场", "角色走位", "镜头时长", "音效清单"]
QUESTION, ANSWER = "回到开场分镜，确认第一幕怎么拍。", "沿用远景开场，引出主角，再切到街景。"
OUT = Path(__file__).with_suffix("")


async def seed(store):
    await seed_project(store)
    await chat._save_chat_message(P, "user", "先讨论片尾配色，保留前面的八个话题。", session_id=S)
    board = chat._empty_board(S, P, CURRENT)
    board.update(goal={"goal": "选择片尾配色"},
                 topic_nodes=[{"title": title, "goal": {"goal": title}} for title in TITLES])
    board["topic_nodes"][0]["decisions"] = [{"content": "沿用手写体"}]
    board["topic_nodes"][3]["decisions"] = [{"agent": "Dev", "content": "采用远景开场"}]
    await chat._save_blackboard(board)


async def exercise(origin):
    async with group_page(origin) as page:
        sidebar = page.locator("#groupBoardSidebar")
        nodes = sidebar.locator(".board-node-title")
        await expect(nodes).to_have_count(8)
        await expect(sidebar.get_by_text("选择片尾配色", exact=True)).to_be_visible()
        await page.screenshot(path=str(OUT) + "_01_恢复前.png", animations="disabled")

        await page.locator("#chatInput").fill(QUESTION)
        async with page.expect_response(lambda r: r.request.method == "POST" and urlsplit(r.url).path == PATH) as post:
            await page.locator("#chatSendBtn").click()
        response = await post.value
        assert response.status == 200 and response.headers["content-type"].startswith("text/event-stream")
        assert response.request.post_data_json["chat_session_id"] == S
        text = (await response.body()).decode()
        route = json.loads(text.split("event: topic_route\n", 1)[1].split("data: ", 1)[1].split("\n", 1)[0])
        assert (route["relation"], route["title"], route["board"]["version"]) == ("resume", TARGET, 2)
        await expect(page.locator("#groupChatMessages .gbs-badge", has_text="回到话题：" + TARGET)).to_be_visible()
        await expect(page.locator("#groupChatMessages .group-board-converge", has_text=ANSWER)).to_be_visible()
        await expect(nodes).to_have_count(8)
        await nodes.filter(has_text=TITLES[0]).click()
        await expect(sidebar.locator(".board-node.open .board-node-body", has_text="沿用手写体")).to_be_visible()
        await expect(sidebar.get_by_text("· [Dev] 采用远景开场", exact=True)).to_be_visible()
        await page.screenshot(path=str(OUT) + "_02_恢复后.png", animations="disabled")

        await page.reload(wait_until="domcontentloaded")
        async with page.expect_response(lambda r: r.request.method == "GET" and urlsplit(r.url).path == PATH) as get:
            await page.locator("#chatModeGroup").click()
        snapshot = await (await get.value).json()
        assert snapshot["board"]["version"] == 3 and snapshot["board"]["topic"] == TARGET
        assert [n["title"] for n in snapshot["board"]["topic_nodes"]] == TITLES[:3] + TITLES[4:] + [CURRENT]
        await expect(nodes).to_have_count(8)
        await expect(page.locator("#groupChatMessages .group-board-converge", has_text=ANSWER)).to_be_visible()


async def main():
    store = Database(":memory:")
    await store.connect()
    try:
        route = AsyncMock(return_value={"topic_relation": "resume", "topic_title": TARGET})
        decide = AsyncMock(return_value={"action": "conclude", "conclusion": ANSWER})
        model = SimpleNamespace(llm_client=None, set_llm_context=None, clear_llm_context=None)
        with patch.object(db, "_db", store._db), patch.object(db, "_write_lock", store._write_lock), \
                patch.object(frontend_pages, "frontend_dir", ROOT / "frontend"), patch.dict(sys.modules, llm_client=model), \
                patch.object(chat, "_pm_route_topic", route), patch.object(chat, "_pm_decide", decide):
            await seed(store)
            async with serve() as origin:
                await exercise(origin)
            route.assert_awaited_once()
            decide.assert_awaited_once()
            print("Edge /app: loaded 8 branches; POST/SSE resumed v2; browser reload restored v3 and 8 branches.")
    finally:
        await store.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
