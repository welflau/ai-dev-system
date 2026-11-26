"""启动临时 HTTP 服务，让 Edge 操作未修改的产品网页、发送群聊消息并截取整个视口。"""
import asyncio
import json
import socket
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import urlsplit

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
with patch("dotenv.load_dotenv"), patch("dotenv.dotenv_values", return_value={}):
    from api import chat, frontend_pages
    from api.projects import get_project, list_projects
    from database import Database, db
    from utils import now_iso

P, S = "studio-review", "storyboard"
NAME, TARGET, CURRENT = "绘本工作室", "开场分镜", "片尾配色"
TITLES = ["片名字体", "街景透视", "对白节奏", TARGET, "场景转场", "角色走位", "镜头时长", "音效清单"]
QUESTION, ANSWER = "回到开场分镜，确认第一幕怎么拍。", "沿用远景开场，引出主角，再切到街景。"
BASE = "/api/projects/{project_id}/chat"
PATH = f"/api/projects/{P}/chat/group/board"
OUT = Path(__file__).with_suffix("")


async def seed(store):
    await store.init_tables()
    now = now_iso()
    await store.insert("projects", {"id": P, "name": NAME, "description": "绘本分镜与色彩评审",
                                    "created_at": now, "updated_at": now})
    await store.insert("chat_sessions", {"id": S, "project_id": P, "source": "group", "title": "分镜评审",
                                         "created_at": now, "updated_at": now})
    await chat._save_chat_message(P, "user", "先讨论片尾配色，保留前面的八个话题。", session_id=S)
    board = chat._empty_board(S, P, CURRENT)
    board.update(goal={"goal": "选择片尾配色"},
                 topic_nodes=[{"title": title, "goal": {"goal": title}} for title in TITLES])
    board["topic_nodes"][0]["decisions"] = [{"content": "沿用手写体"}]
    board["topic_nodes"][3]["decisions"] = [{"agent": "Dev", "content": "采用远景开场"}]
    await chat._save_blackboard(board)


@asynccontextmanager
async def serve():
    app = FastAPI()
    app.include_router(frontend_pages.router)
    app.mount("/static", StaticFiles(directory=ROOT / "frontend"))
    for path, handler in [
        ("/api/projects", list_projects), ("/api/projects/{project_id}", get_project),
        ("/api/chat/sessions", chat.list_global_sessions),
        (BASE + "/sessions", chat.list_sessions), (BASE + "/sessions/{session_id}/messages", chat.get_session_messages),
        (BASE + "/history", chat.get_chat_history), (BASE + "/group/board", chat.get_group_board),
    ]:
        app.add_api_route(path, handler, methods=["GET"])
    app.add_api_route(BASE + "/group/board", chat.group_board, methods=["POST"])
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        config = uvicorn.Config(app, lifespan="off", access_log=False, log_level="error")
        server = uvicorn.Server(config)
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(15):
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError("网页测试服务未启动")
                    await asyncio.sleep(.05)
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            server.should_exit = True
            await task


async def exercise(origin):
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="msedge")
        page = await browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1,
                                      service_workers="block", locale="zh-CN")
        page.set_default_timeout(10000)

        async def local_only(route):
            if route.request.url.startswith(origin + "/"):
                await route.continue_()
            else:
                await route.abort()

        await page.route("**/*", local_only)
        await page.goto(origin + "/app", wait_until="domcontentloaded")
        await page.locator("#chatPanelTitleArea").click()
        await page.locator("#psSwitcherList .ps-item", has_text=NAME).click()
        await page.locator("#chatModeGroup").click()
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
        await browser.close()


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
