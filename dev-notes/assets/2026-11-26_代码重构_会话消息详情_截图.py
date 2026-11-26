"""把三个真实 ASGI 响应和内存 SQLite 的写入计数记录为测试截图。"""
import asyncio
from html import escape
from pathlib import Path
import sys
from unittest.mock import patch

import aiosqlite
from fastapi import FastAPI
import httpx
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
with patch("dotenv.load_dotenv"), patch("dotenv.dotenv_values", return_value={}):
    from api import chat
    from database import db


async def capture():
    project = "/api/projects/alpha/chat/sessions/shared/messages"
    global_path = "/api/chat/sessions/shared/messages"
    app = FastAPI()
    app.include_router(chat.router)
    app.include_router(chat.global_chat_router)
    records = []
    async with aiosqlite.connect(":memory:") as conn:
        conn.row_factory = aiosqlite.Row
        await conn.executescript((ROOT / "backend/tests/api/fixtures/chat_session_messages.sql").read_text("utf8"))
        with patch.object(db, "_db", conn):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                for label, path, key in [("项目 · 首次", project, "a-2"), ("项目 · 再次", project, "a-2"),
                                         ("全局", global_path, "g-1")]:
                    before = conn.total_changes
                    r = await client.get(path)
                    r.raise_for_status()
                    card = next(m for m in r.json()["messages"] if m["id"] == key)
                    records.append((label, r.status_code, key, card["action_state"], conn.total_changes - before))
    assert [(r[3], r[4]) for r in records] == [("executed", 1), ("executed", 0), ("pending", 0)]
    rows = "".join("<tr>" + "".join(f"<td>{escape(str(v))}</td>" for v in record) + "</tr>" for record in records)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="msedge")
        page = await browser.new_page(viewport={"width": 900, "height": 480}, offline=True)
        await page.set_content("""<!doctype html><meta charset="utf-8"><style>
          *{box-sizing:border-box}body{margin:0;font:17px/1.55 'Microsoft YaHei',sans-serif;color:#193d39}
          main{padding:26px 34px;border-top:6px solid #28675d;background:#f5faf6}
          h1{margin:.25em 0;font-size:28px}p{margin:0 0 1em}table{width:100%;border-collapse:collapse;background:white}
          th,td{text-align:left;padding:9px 12px;border-bottom:1px solid #c5d9d1}th{background:#e0eee5}
          footer{margin-top:1em;font-size:14px;color:#446355}
          </style><main><small>代码重构　/　DEVNOTE 23　/　HTTP 回归实测</small>
          <h1>同一张工单卡，两次项目读取只回填一次</h1>
          <p>全局会话也有同名工单，但读取不会回填。表中行数来自本次请求前后的 SQLite 计数。</p>
          <table><thead><tr><th>读取</th><th>HTTP</th><th>合成消息 ID</th><th>返回状态</th>
          <th>写入行数</th></tr></thead><tbody>""" + rows + """</tbody></table>
          <footer>内存 SQLite · 项目 alpha / 全局 · 使用相同会话标识 shared</footer></main>""")
        await page.locator("main").screenshot(path=str(Path(__file__).with_suffix(".png")))
        await browser.close()
    print(records)


if __name__ == "__main__":
    asyncio.run(capture())
