"""生成两次保存后从刷新接口读回的黑板卡；只使用内存 SQLite 和进程内 ASGI。"""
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
    from api.chat import router
    from database import SCHEMA_SQL, Database, db
    from services.chat.blackboard import empty_blackboard, save_blackboard

PAGE = """<!doctype html><meta charset="utf-8"><style>
*{box-sizing:border-box}body{margin:0;background:#f4f7fa;color:#203449;font:16px/1.55 "Microsoft YaHei",sans-serif}
main{padding:24px 28px;border-top:6px solid #356895}small,footer{color:#436780}h1{font-size:26px;margin:8px 0}
p{margin:0 0 16px}.grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}section{background:white;
border:1px solid #cbd9e5;border-radius:8px;padding:14px}h2{font-size:17px;margin:0 0 8px;color:#305977}
.group-board-card{border-left:3px solid #9a79ba;padding:4px 12px}.group-board-title,.board-sec{font-weight:bold}
.board-sec{margin-top:8px;font-size:14px;color:#476178}.board-item{padding-left:4px}footer{margin-top:16px}
</style><main><small>DEVNOTE 30　/　代码重构　/　Edge 刷新实测</small>
<h1>同一场群聊，两次保存后的黑板</h1><p>项目：绘本工作室　·　会话：分镜评审</p>
<div class="grid"></div><footer>两张卡均由产品前端渲染；版本号和内容来自各次 GET 返回的快照。</footer></main>"""


async def capture():
    js = (ROOT / "frontend/app.js").read_text(encoding="utf8")
    names = ("escapeHtml", "_renderBoardSummary", "_renderGroupBoardCard", "_syncGroupBoardPlacement")
    functions = "\n".join(re.search(rf"^function {name}\(.*?^\}}", js, re.S | re.M).group() for name in names)
    store = Database(":memory:")
    await store.connect()
    try:
        await store._db.executescript(SCHEMA_SQL)
        app = FastAPI()
        app.include_router(router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://sample") as client, \
                async_playwright() as pw:
            browser = await pw.chromium.launch(channel="msedge")
            page = await browser.new_page(viewport={"width": 900, "height": 540}, offline=True)
            await page.set_content(PAGE)
            await page.add_script_tag(content=functions)

            async def read():
                result = await client.get("/api/projects/studio/chat/group/board", params={"session_id": "review"})
                result.raise_for_status()
                return result.json()["board"]

            await page.expose_function("readSnapshot", read)
            board = empty_blackboard("review", "studio", "分镜评审")
            board.update(goal={"goal": "确定开场镜头"}, proposals=[{"agent": "Dev", "content": "先画三张草图"}])
            with patch.object(db, "_db", store._db), patch.object(db, "_write_lock", store._write_lock):
                for version in (1, 2):
                    if version == 2:
                        board["decisions"].append({"agent": "PM", "content": "采用第二张草图"})
                    await save_blackboard(board)
                    actual = await page.evaluate("""async () => {
                        const b=await readSnapshot(), s=document.createElement('section');
                        const h=document.createElement('h2'); h.textContent='刷新读取 · v'+b.version;
                        const c=document.createElement('div'); c.id='groupChatMessages';
                        s.append(h,c); document.querySelector('.grid').appendChild(s);
                        _renderGroupBoardCard(b); c.removeAttribute('id'); return b.version;
                    }""")
                    assert actual == version
            cards = page.locator(".group-board-card")
            assert await cards.count() == 2
            assert "先画三张草图" in await cards.first.inner_text() and "共识" not in await cards.first.inner_text()
            assert "采用第二张草图" in await cards.last.inner_text()
            await page.locator("main").screenshot(path=str(Path(__file__).with_suffix(".png")))
            await browser.close()
    finally:
        await store.disconnect()


if __name__ == "__main__":
    asyncio.run(capture())
