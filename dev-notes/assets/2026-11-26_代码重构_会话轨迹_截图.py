"""将内存 SQL 样本的 HTTP 响应交给产品轨迹组件，在离线 Edge 中截图。"""
import asyncio
from pathlib import Path
import re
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
    sample = (ROOT / "backend/tests/api/fixtures/chat_session_trace.sql").read_text("utf8")
    # 与产品时间字段的 ISO 格式一致，以便组件 slice(11,19) 显示时分秒。
    sample = re.sub(r"'(\d{2}:\d{2})'", r"'2026-11-26T\1:00'", sample)
    app = FastAPI()
    app.include_router(chat.router)
    async with aiosqlite.connect(":memory:") as conn:
        conn.row_factory = aiosqlite.Row
        await conn.executescript(sample)
        await conn.execute("PRAGMA query_only=ON")
        with patch.object(db, "_db", conn):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                response = await client.get("/api/projects/alpha/chat/sessions/draft/trace")
                response.raise_for_status()

    src = (ROOT / "frontend/app.js").read_text("utf8")
    names = ("escHtml", "_renderChatTraceInto", "_renderTraceTurn", "_renderTraceMessage",
             "_renderTraceThinking", "_renderTraceEvent")
    functions = "\n".join(re.search(rf"^function {name}\(.*?^\}}", src, re.M | re.S).group() for name in names)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="msedge")
        page = await browser.new_page(viewport={"width": 900, "height": 1024}, offline=True)
        await page.set_content('''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
            <main id="paper"><small>代码重构　/　DEVNOTE 24　/　合成会话</small><h1>分镜讨论 · 会话轨迹</h1>
            <p class="chat-trace-meta" id="meta"></p><div class="chat-trace-body" id="trace"></div></main></html>''')
        await page.add_style_tag(path=str(ROOT / "frontend/styles.css"))
        await page.add_style_tag(content="""body{display:block}#paper{width:900px;padding:22px 30px;
          background:#111520;color:#e7ecf4;font:15px/1.5 "Microsoft YaHei",sans-serif}
          #paper h1{font-size:24px;margin:.3em 0}#meta{display:flex;gap:16px;margin:.7em 0 1em}""")
        await page.add_script_tag(content=functions)
        await page.evaluate("d=>_renderChatTraceInto(d,document.querySelector('#trace'),document.querySelector('#meta'))",
                            response.json())
        assert await page.locator("details.trace-turn").count() == 2
        assert "tokens 150→20" in await page.locator("#meta").inner_text()
        assert await page.locator(".trace-ev-end").count() == 1
        assert "早期备忘" in await page.locator(".trace-turn-orphan").inner_text()
        await page.locator("#paper").screenshot(path=str(Path(__file__).with_suffix(".png")))
        await browser.close()
    print("Edge: 2 turns, 150/20 tokens, 1 end marker, 1 historical message")


if __name__ == "__main__":
    asyncio.run(capture())
