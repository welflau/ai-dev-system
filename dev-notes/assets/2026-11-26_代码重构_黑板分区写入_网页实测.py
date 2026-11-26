"""在实际 /app 中验证分区写入；保留发送前和刷新后的全视口截图。"""
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import urlsplit

from playwright.async_api import expect
from 代码重构_群聊网页测试工具 import Database, P, PATH, ROOT, S, chat, db, frontend_pages, group_page, seed_project, serve

OUT = Path(__file__).with_suffix("")
AGENT = "DevAgent"
OLD, NEW, ART = "预留第二机位", "首镜采用单机位远景", "分镜表 v1"
REQUEST = "去掉第二机位，把单机位远景记入共识，保留现有分镜表。"
ANSWER = "按单机位方案进入绘制，分镜表无需重建。"


async def seed(store):
    await seed_project(store)
    await chat._save_chat_message(P, "user", "先保留第二机位作为备选，分镜表已登记。", session_id=S)
    board = chat._empty_board(S, P, "开场拍摄方案")
    board.update(goal={"goal": "定下开场镜头的机位"},
                 proposals=[{"agent": AGENT, "content": OLD}], artifacts=[{"agent": AGENT, "content": ART}])
    await chat._save_blackboard(board)


async def exercise(origin):
    async with group_page(origin) as page:
        sidebar = page.locator("#groupBoardSidebar")
        def line(value):
            return sidebar.get_by_text(f"· [{AGENT}] {value}", exact=True)

        await expect(line(OLD)).to_be_visible()
        await expect(line(ART)).to_be_visible()
        await expect(line(NEW)).to_have_count(0)
        await page.screenshot(path=str(OUT) + "_01_发送前.png", animations="disabled")

        await page.locator("#chatInput").fill(REQUEST)
        async with page.expect_response(lambda r: r.request.method == "POST" and urlsplit(r.url).path == PATH) as post:
            await page.locator("#chatSendBtn").click()
        response = await post.value
        assert response.status == 200 and response.headers["content-type"].startswith("text/event-stream")
        assert response.request.post_data_json["chat_session_id"] == S
        chunks = (await response.body()).decode().split("\n\n")
        updates = [json.loads(c.split("\ndata: ", 1)[1]) for c in chunks if c.startswith("event: board_update\n")]
        assert len(updates) == 1 and updates[0]["changed_sections"] == ["decisions", "proposals"]
        assert updates[0]["board"]["version"] == 2
        await expect(line(NEW)).to_be_visible()
        await expect(line(OLD)).to_have_count(0)
        await expect(line(ART)).to_have_count(1)
        await expect(page.locator("#groupChatMessages .group-board-converge", has_text=ANSWER)).to_be_visible()

        await page.reload(wait_until="domcontentloaded")
        async with page.expect_response(lambda r: r.request.method == "GET" and urlsplit(r.url).path == PATH) as read:
            await page.locator("#chatModeGroup").click()
        restored = (await (await read.value).json())["board"]
        assert restored["version"] == 3 and restored["facts"] == restored["proposals"] == []
        assert restored["artifacts"] == [{"agent": AGENT, "content": ART}]
        assert [e["content"] for e in restored["decisions"]] == [NEW, ANSWER]
        await expect(line(OLD)).to_have_count(0)
        await expect(line(ART)).to_be_visible()
        await expect(line(NEW)).to_be_visible()
        await expect(page.locator("#groupChatMessages .group-board-converge", has_text=ANSWER)).to_be_visible()
        await page.screenshot(path=str(OUT) + "_02_刷新后.png", animations="disabled")


async def main():
    store = Database(":memory:")
    await store.connect()
    try:
        route = AsyncMock(return_value={"topic_relation": "continue"})
        decide = AsyncMock(side_effect=[{"action": "ask", "targets": [AGENT], "question": REQUEST},
                                        {"action": "conclude", "conclusion": ANSWER}])
        reply = AsyncMock(return_value={
            "public_message": "第二机位已移除，现有分镜表可继续使用。", "blackboard_writes": [
                {"section": "artifacts", "content": ART},
                {"section": "facts", "op": "remove", "content": "不存在的备注"},
                {"section": "proposals", "op": "remove", "content": OLD},
                {"section": "decisions", "content": f"[{AGENT}]：{NEW}"},
            ]})
        client = SimpleNamespace(chat_json=reply)
        model = SimpleNamespace(llm_client=client, get_effective_llm_client=AsyncMock(return_value=client),
                                set_llm_context=lambda **kw: None, clear_llm_context=lambda: None)
        with patch.object(db, "_db", store._db), patch.object(db, "_write_lock", store._write_lock), \
                patch.object(frontend_pages, "frontend_dir", ROOT / "frontend"), patch.dict(sys.modules, llm_client=model), \
                patch.object(chat, "_pm_route_topic", route), patch.object(chat, "_pm_decide", decide):
            await seed(store)
            async with serve() as origin:
                await exercise(origin)
            reply.assert_awaited_once()
            assert f"proposals:\n  - [{AGENT}] {OLD}" in reply.await_args.args[0][0]["content"]
            print("Edge /app: effective sections decisions/proposals only; reloaded v3; artifact unchanged.")
    finally:
        await store.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
