"""在 Edge 执行产品的新建会话函数，通过 ASGI 访问真实路由；只写进程内 SQLite。"""
import asyncio
import re
import sys
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
with patch("dotenv.load_dotenv"), patch("dotenv.dotenv_values", return_value={}):
    from api import chat
    from database import Database, db

ORIGIN = "http://session.test"
PATHS = ["/api/projects/alpha/chat/sessions", "/api/chat/sessions"]
PAGE = """<!doctype html><meta charset="utf-8"><style>
*{box-sizing:border-box}body{margin:0;font:16px/1.6 "Microsoft YaHei",sans-serif;color:#203c37;background:#f5f9f6}
main{padding:23px 30px 26px;border-top:6px solid #28735c}small{color:#386a59}
h1{font-size:26px;margin:5px 0}p{margin:0 0 15px}table{width:100%;border-collapse:collapse;background:white}
td,th{border-bottom:1px solid #d3e2da;padding:11px 9px;text-align:left}th{background:#e6f1eb}
td:nth-child(2),footer{font:14px/1.6 Consolas,monospace}footer{margin-top:14px;color:#36614d}
</style><main><small>DEVNOTE 26　/　代码重构　/　Edge 运行记录</small>
<h1>两个入口分别新建了一条空会话</h1><p>前端切换到的会话 ID、写入归属和所属列表中的消息数：</p>
<table><thead><tr><th>入口</th><th>当前会话 ID</th><th>数据库归属</th><th>标题</th><th>来源</th>
<th>消息数</th></tr></thead><tbody></tbody></table><footer></footer></main>"""


async def capture(memory):
    app = FastAPI()
    app.include_router(chat.router)
    app.include_router(chat.global_chat_router)
    src = (ROOT / "frontend/app.js").read_text(encoding="utf8")
    js = "\n".join(re.search(rf"^(?:async )?function {name}\(.*?^\}}", src, re.M | re.S).group()
                   for name in ("api", "_sessionApiBase", "newChatSession"))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client, \
            async_playwright() as pw:
        browser = await pw.chromium.launch(channel="msedge")
        page = await browser.new_page(viewport={"width": 940, "height": 430})
        observed = []

        async def forward(route):
            req = route.request
            if req.url == ORIGIN + "/" and req.method == "GET":
                return await route.fulfill(content_type="text/html; charset=utf-8", body=PAGE)
            if req.url not in [ORIGIN + p for p in PATHS] or req.method not in {"POST", "GET"}:
                return await route.abort()
            if req.method == "POST":
                assert req.post_data_json == {}
            r = await client.request(req.method, req.url, content=req.post_data,
                                     headers={"Content-Type": "application/json"})
            observed.append((req.method, req.url[len(ORIGIN):], r.status_code))
            await route.fulfill(status=r.status_code, content_type="application/json", body=r.content)

        with patch.object(db, "insert", memory.insert), patch.object(db, "fetch_all", memory.fetch_all):
            await page.route("**/*", forward)
            await page.goto(ORIGIN + "/")
            await page.add_script_tag(content=js + """
                const API='/api'; let currentProjectId, _currentChatSessionId, chatHistory;
                function _updateChatPanelSessionTitle() {} function refreshSessionMaterials() {}
                function showChatWelcome() {} function _persistChatWorkspace() {}
            """)
            ids = []
            for owner in ("alpha", None):
                ids.append(await page.evaluate("""async owner=>{
                    currentProjectId=owner; await newChatSession(); return _currentChatSessionId
                }""", owner))
            assert all(ids) and ids[0] != ids[1]
            rows = []
            for i, (path, owner) in enumerate(zip(PATHS, ("alpha", None))):
                sessions = await page.evaluate("p=>api(p).then(r=>r.sessions)", path.removeprefix("/api"))
                created, = [s for s in sessions if s["id"] in ids]
                row = await memory.fetch_one("SELECT * FROM chat_sessions WHERE id = ?", (ids[i],))
                assert row["project_id"] == owner and created["id"] == row["id"]
                assert created["title"] == row["title"] == "新对话" and created["source"] == row["source"] == "chat"
                assert created["message_count"] == 0 and row["created_at"] == row["updated_at"]
                rows.append(["项目" if owner else "全局", row["id"], row["project_id"] or "NULL",
                             row["title"], row["source"], created["message_count"]])
            assert observed == [(m, p, 200) for m in ("POST", "GET") for p in PATHS]
            await page.locator("tbody").evaluate("""(body,rows)=>rows.forEach(row=>{
                const tr=body.insertRow(); row.forEach(v=>tr.insertCell().textContent=v);
            })""", rows)
            await page.locator("footer").evaluate("(el,text)=>el.textContent=text",
                                                 "　|　".join(f"{m} {p} → {s}" for m, p, s in observed[:2]))
            await page.locator("main").screenshot(path=str(Path(__file__).with_suffix(".png")))
        await browser.close()
    print("Edge: project and global POST/GET 200, active IDs match stored rows and scoped lists")


async def main():
    memory = Database(":memory:")
    await memory.connect()
    try:
        await memory.init_tables()
        await capture(memory)
    finally:
        await memory.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
