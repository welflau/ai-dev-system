"""用真实 PM 生成器、内存 SQLite 和产品前端渲染话题恢复前后的两块黑板。"""
import asyncio
import json
import re
import sys
from contextlib import aclosing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
with patch("dotenv.load_dotenv"), patch("dotenv.dotenv_values", return_value={}):
    from api import chat
    from database import Database, SCHEMA_SQL, db

TITLES = ["片名字体", "街景透视", "对白节奏", "开场分镜", "场景转场", "角色走位", "镜头时长", "音效清单"]
PAGE = """<!doctype html><meta charset="utf-8"><style>
*{box-sizing:border-box}body{margin:0;font:15px/1.55 'Microsoft YaHei',sans-serif;color:#263d42;background:#f2f7f6}
main{border-top:6px solid #297166;padding:20px 26px}small,footer{color:#486963}h1{font-size:24px;margin:5px 0}
p{margin:0 0 13px}.grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}section{background:white;
border:1px solid #bbd3ce;border-radius:8px;padding:13px 16px}h2{font-size:17px;color:#15655c;margin:0 0 8px}
.board-sec{font-weight:bold;color:#466865;margin-top:6px}.board-node-title{border-bottom:1px solid #e8efef;
cursor:pointer}.board-node-body{display:none;padding:4px 12px;background:#eff7f5}
.board-node.open .board-node-body{display:block}footer{margin-top:10px}</style>
<main><small>DEVNOTE 31　/　代码重构　/　Edge 实测</small><h1>恢复一个话题，保留另外七个分支</h1>
<p>回到「开场分镜」后，「片尾配色」成为最新归档。最早的「片名字体」仍可展开。</p>
<div class="grid"></div><footer>两张卡分别取自 board_init、topic_route 事件；版本来自实际保存的快照。</footer></main>"""


async def snapshots():
    store = Database(":memory:")
    await store.connect()
    try:
        await store._db.executescript(SCHEMA_SQL)
        board = chat._empty_board("review", "studio", "片尾配色")
        board.update(goal={"goal": "选择片尾配色"}, topic_nodes=[{"title": t, "goal": {"goal": t}} for t in TITLES])
        board["topic_nodes"][0]["decisions"] = [{"content": "沿用手写体"}]
        board["topic_nodes"][3]["decisions"] = [{"agent": "Dev", "content": "采用远景开场"}]
        fake_llm = SimpleNamespace(llm_client=None, set_llm_context=None, clear_llm_context=None)
        decision = {"topic_relation": "resume", "topic_title": "开场分镜"}
        with patch.object(db, "_db", store._db), patch.object(db, "_write_lock", store._write_lock), \
                patch.dict(sys.modules, llm_client=fake_llm), patch.object(chat, "_save_chat_message", AsyncMock()), \
                patch.object(chat, "_pm_route_topic", AsyncMock(return_value=decision)):
            await chat._save_blackboard(board)
            req = chat.GroupBoardRequest(message="回到开场分镜", chat_session_id="review")
            async with aclosing(chat._group_board_pm_generator("studio", {}, req)) as stream:
                async for chunk in stream:
                    name, payload = chunk.decode().strip().split("\ndata: ", 1)
                    if name == "event: board_init":
                        before = json.loads(payload)["board"]
                    elif name == "event: topic_route":
                        result = json.loads(payload)
                        assert result["relation"] == "resume" and result["title"] == "开场分镜"
                        after = result["board"]
                        assert after == await chat._load_blackboard("studio", "review")
                        assert [n["title"] for n in after["topic_nodes"]] == TITLES[:3] + TITLES[4:] + ["片尾配色"]
                        return before, after
        raise AssertionError("没有收到话题切换事件")
    finally:
        await store.disconnect()


async def capture():
    before, after = await snapshots()
    js = (ROOT / "frontend/app.js").read_text(encoding="utf8")
    names = ("escapeHtml", "_bigrams", "_criterionCovered", "_countDone", "_renderTopicNodeHtml", "_renderBoardSummary")
    functions = "\n".join(re.search(rf"^function {name}\(.*?^\}}", js, re.S | re.M).group() for name in names)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="msedge")
        page = await browser.new_page(offline=True, viewport={"width": 890, "height": 680})
        await page.set_content(PAGE)
        await page.add_script_tag(content=functions)
        for label, board in [("恢复前", before), ("恢复后", after)]:
            await page.evaluate("""([label,b])=>{
                const s=document.createElement('section'), h=document.createElement('h2'), body=document.createElement('div');
                h.textContent=label+' · '+b.topic+' · v'+b.version; body.innerHTML=_renderBoardSummary(b);
                s.append(h,body); document.querySelector('.grid').appendChild(s);
            }""", [label, board])
        cards = page.locator("section")
        assert await cards.first.locator(".board-node").count() == await cards.last.locator(".board-node").count() == 8
        await cards.last.locator(".board-node-title", has_text="片名字体").click()
        assert await cards.last.get_by_text("· 沿用手写体", exact=True).is_visible()
        assert await cards.last.get_by_text("· [Dev] 采用远景开场", exact=True).is_visible()
        await page.locator("main").screenshot(path=str(Path(__file__).with_suffix(".png")))
        await browser.close()


if __name__ == "__main__":
    asyncio.run(capture())
