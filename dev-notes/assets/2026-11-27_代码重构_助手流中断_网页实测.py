"""启动 /app 的隔离验收样本：项目助手吐出一段草稿后中断；重新发送可成功。"""
import asyncio
import socket
import sys
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
with patch("dotenv.load_dotenv"), patch("dotenv.dotenv_values", return_value={}):
    from api import chat, frontend_pages
    from api.projects import get_project, list_projects
    from api.tickets import get_board
    from database import Database, db
    from utils import now_iso

PROJECT, SESSION = "stream-review", "draft-review"
DRAFT = "开场先用远景交代绘本工作室的位置。"


async def sample_model(**kw):
    if "重试" in kw["user_message"]:
        assert kw["history"] == [], "中断的上下文不应传给重试轮"
        yield {"type": "text_delta", "delta": "分镜已核对，可以开始绘制。"}
        yield {"type": "message_done"}
    else:
        yield {"type": "text_delta", "delta": DRAFT}
        raise RuntimeError("分镜模型连接中断（验收样本）")


async def no_mcp():
    for event in ():
        yield event


async def exercise(origin):
    from playwright.async_api import async_playwright, expect
    from urllib.parse import urlsplit

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="msedge", headless=True)
        page = await browser.new_page(viewport={"width": 1440, "height": 900}, locale="zh-CN",
                                      service_workers="block")
        page.set_default_timeout(10000)

        async def local_only(route):
            if route.request.url.startswith(origin + "/"):
                await route.continue_()
            else:
                await route.abort()

        async def shot(name):
            target = Path(__file__).with_name(Path(__file__).stem + "_" + name + ".png")
            await page.screenshot(path=str(target), animations="disabled")

        try:
            await page.route("**/*", local_only)
            await page.goto(origin + "/app", wait_until="domcontentloaded")
            await page.locator("#chatPanelTitleArea").click()
            await page.locator("#psSwitcherList .ps-item", has_text="绘本工作室").click()
            messages = page.locator("#chatMessages")
            await expect(messages).to_contain_text("分镜表已经就绪")
            field, send = page.locator("#chatInput"), page.locator("#chatSendBtn")
            await field.fill("请核对开场分镜。")
            await shot("01_发送前")
            async with page.expect_response(lambda r: urlsplit(r.url).path.endswith("/chat/stream")) as post:
                await send.click()
            response = await post.value
            body = (await response.body()).decode()
            assert response.ok and "event: error" in body and "event: message_done" not in body
            await expect(messages).to_contain_text("分镜模型连接中断")
            await shot("02_中断")
            await page.reload(wait_until="domcontentloaded")
            bubbles = messages.locator(".assistant .chat-msg-bubble", has_text=DRAFT)
            await expect(bubbles).to_have_count(1)
            await expect(bubbles).to_be_visible()
            await expect(messages).not_to_contain_text("操作已完成。")
            await shot("03_刷新后")
            await field.fill("重试核对开场分镜。")
            await send.click()
            await expect(messages).to_contain_text("分镜已核对，可以开始绘制。")
            await expect(bubbles).to_have_count(1)
            print("Edge /app: error SSE, one restored draft and successful retry verified.", flush=True)
        finally:
            await browser.close()


async def main():
    store = Database(":memory:")
    await store.connect()
    try:
        await store.init_tables()
        now = now_iso()
        await store.insert("projects", {"id": PROJECT, "name": "绘本工作室", "description": "开场分镜校对",
                                        "created_at": now, "updated_at": now})
        await store.insert("chat_sessions", {"id": SESSION, "project_id": PROJECT, "source": "chat",
                                             "title": "开场分镜校对", "created_at": now, "updated_at": now})
        agent = SimpleNamespace(chat_stream=sample_model)
        with ExitStack() as stack:
            stack.enter_context(patch.object(db, "_db", store._db))
            stack.enter_context(patch.object(db, "_write_lock", store._write_lock))
            stack.enter_context(patch.object(frontend_pages, "frontend_dir", ROOT / "frontend"))
            stack.enter_context(patch.dict(sys.modules, {
                "agents.chat_assistant": SimpleNamespace(_TOOL_LABELS_PY={}),
                "agent_registry": SimpleNamespace(get_registry=lambda: {"ChatAssistant": lambda: agent}),
            }))
            stack.enter_context(patch.object(chat, "_stream_mcp_status_events", no_mcp))
            stack.enter_context(patch.object(chat, "_detect_and_handle_path", AsyncMock(return_value=None)))
            stack.enter_context(patch.object(chat, "_build_project_context", AsyncMock(return_value={})))
            meta = dict(api_format=None, cli_type=None, llm_model=None)
            stack.enter_context(patch.object(chat, "_snapshot_llm_meta", AsyncMock(return_value=meta)))
            await chat._save_chat_message(PROJECT, "assistant", "分镜表已经就绪，请发来要核对的镜头。", session_id=SESSION)
            app = FastAPI()
            app.include_router(frontend_pages.router)
            app.mount("/static", StaticFiles(directory=ROOT / "frontend"))
            base = "/api/projects/{project_id}/chat"
            for route, fn in [
                ("/api/projects", list_projects), ("/api/projects/{project_id}", get_project),
                ("/api/projects/{project_id}/board", get_board),
                ("/api/chat/sessions", chat.list_global_sessions), (base + "/sessions", chat.list_sessions),
                (base + "/sessions/{session_id}/messages", chat.get_session_messages),
                (base + "/history", chat.get_chat_history),
            ]:
                app.add_api_route(route, fn)
            app.add_api_route(base + "/sessions", chat.create_session, methods=["POST"])
            app.add_api_route(base + "/stream", chat.chat_stream, methods=["POST"])

            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                print(f"http://127.0.0.1:{sock.getsockname()[1]}/app", flush=True)
                server = uvicorn.Server(uvicorn.Config(app, lifespan="off", access_log=False, log_level="error"))
                task = asyncio.create_task(server.serve(sockets=[sock]))
                try:
                    async with asyncio.timeout(15):
                        while not server.started:
                            if task.done():
                                await task
                                raise RuntimeError("临时服务未启动")
                            await asyncio.sleep(.05)
                    await exercise(f"http://127.0.0.1:{sock.getsockname()[1]}")
                finally:
                    server.should_exit = True
                    await task
    finally:
        await store.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
