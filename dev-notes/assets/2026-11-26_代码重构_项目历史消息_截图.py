"""用产品 loadChatHistory 走回退路径；测试表格显示实际传给消息气泡的参数。"""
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

PAGE = """<!doctype html><meta charset="utf-8"><style>
*{box-sizing:border-box}body{margin:0;color:#20373d;background:#f1f6f4;font:16px/1.55 "Microsoft YaHei",sans-serif}
main{padding:24px 32px 30px;border-top:6px solid #286858}h1{font-size:26px;margin:.25em 0}
p{margin:.4em 0 1em}table{width:100%;border-collapse:collapse;background:white}th,td{text-align:left;padding:7px 11px;
border-bottom:1px solid #cbdcd4}th{background:#deece5}small,footer{color:#45625b}footer{margin-top:12px}
</style><main><small>代码重构 / DEVNOTE 25 / 接口回退实测</small><h1>没有当前会话时，项目历史仍能显示</h1>
<p>合成项目 alpha：前端加载函数传给气泡组件的顺序和正文。</p>
<table><thead><tr><th>时间</th><th>角色</th><th>显示正文</th></tr></thead><tbody id="chatMessages"></tbody></table>
<footer id="requests"></footer></main>"""


async def capture():
    app = FastAPI()
    app.include_router(chat.router)
    seed = (ROOT / "backend/tests/api/fixtures/chat_project_history.sql").read_text("utf8")
    script = (ROOT / "frontend/app.js").read_text("utf8")
    load_history = re.search(r"^async function loadChatHistory\(\).*?^\}", script, re.M | re.S).group()
    async with aiosqlite.connect(":memory:") as conn, async_playwright() as pw:
        conn.row_factory = aiosqlite.Row
        await conn.executescript(seed)
        await conn.execute("UPDATE chat_messages SET action_data='旧版纯文本' WHERE id='m5'")
        await conn.execute("PRAGMA query_only=ON")
        browser = await pw.chromium.launch(channel="msedge")
        page = await browser.new_page(offline=True, viewport={"width": 880, "height": 580})
        await page.set_content(PAGE)
        with patch.object(db, "_db", conn):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                async def history(path):
                    assert path == "/projects/alpha/chat/history?limit=50"
                    res = await client.get("/api" + path)
                    res.raise_for_status()
                    return res.json()

                await page.expose_function("originalApi", history)
                await page.add_script_tag(content=load_history + """
                    const currentProjectId='alpha', chatSending=false, _streamAbortController=null;
                    let _currentChatSessionId=null, chatHistory=[], calls=[];
                    async function api(path) {
                        if (path!='/projects/alpha/chat/sessions?limit=10') throw Error(path);
                        calls.push(path); return {sessions:[]};
                    }
                    function _chatLoadStart(){return 1} function _chatLoadStale(){return false}
                    function _markChatRendered(){} function _updateChatPanelSessionTitle(){}
                    function scrollChatToBottom(){} function _msgLlmMeta(){return null}
                    function showChatWelcome(){throw Error('历史加载失败')}
                    function appendChatBubble(role,content,time) {
                        const tr=document.getElementById('chatMessages').insertRow();
                        for(const v of [time,role==='user'?'用户':'助手',content||'（空正文）']) tr.insertCell().textContent=v;
                    }
                """)
                await page.evaluate("loadChatHistory()")
                assert await page.evaluate("calls.length") == 1
                assert await page.locator("#chatMessages tr td:last-child").all_text_contents() == [
                    "起草分镜", "文档「outline.md」已生成。", "文档「分镜表」已生成。", "草案已归档。",
                    "（空正文）", "操作已完成。", "保留这段文字。"]
                await page.locator("#requests").evaluate(
                    "(el)=>el.textContent='会话列表：模拟空结果 → 项目历史：HTTP 200 → 7 条消息（只读内存库）'")
                await page.locator("main").screenshot(path=str(Path(__file__).with_suffix(".png")))
        await browser.close()
    print("Edge: empty session list → project history GET 200 → seven ordered messages")


if __name__ == "__main__":
    asyncio.run(capture())
