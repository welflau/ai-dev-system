"""群聊网页验收共用的本机服务、内存样本和完整 Edge 页面。"""
import asyncio
import socket
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
with patch("dotenv.load_dotenv"), patch("dotenv.dotenv_values", return_value={}):
    from api import chat, frontend_pages
    from api.projects import get_project, list_projects
    from api.tickets import get_board
    from database import Database, db
    from utils import now_iso

P, S = "studio-review", "storyboard"
NAME = "绘本工作室"
BASE = "/api/projects/{project_id}/chat"
PATH = f"/api/projects/{P}/chat/group/board"


async def seed_project(store):
    await store.init_tables()
    now = now_iso()
    await store.insert("projects", {"id": P, "name": NAME, "description": "绘本分镜与色彩评审",
                                    "created_at": now, "updated_at": now})
    await store.insert("chat_sessions", {"id": S, "project_id": P, "source": "group", "title": "分镜评审",
                                         "created_at": now, "updated_at": now})


@asynccontextmanager
async def serve():
    app = FastAPI()
    app.include_router(frontend_pages.router)
    app.mount("/static", StaticFiles(directory=ROOT / "frontend"))
    for path, handler in [
        ("/api/projects", list_projects), ("/api/projects/{project_id}", get_project),
        ("/api/projects/{project_id}/board", get_board), ("/api/chat/sessions", chat.list_global_sessions),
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


@asynccontextmanager
async def group_page(origin):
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
        try:
            yield page
        finally:
            await browser.close()
