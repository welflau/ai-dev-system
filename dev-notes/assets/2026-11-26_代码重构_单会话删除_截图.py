"""Edge 操作产品的删除函数；HTTP 只进 ASGI，SQLite 和素材均为临时样本。"""
import asyncio
import re
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
with patch("dotenv.load_dotenv"), patch("dotenv.dotenv_values", return_value={}):
    from api import chat
    from database import Database, db
    from materials import registry

PAGE = """<!doctype html><meta charset="utf-8"><style>
*{box-sizing:border-box}body{margin:0;background:#f4f8f5;color:#203c37;font:16px/1.6 "Microsoft YaHei",sans-serif}
main{padding:22px 28px 25px;border-top:6px solid #28735c}small{color:#386a59}
h1{font-size:26px;margin:5px 0 1px}p{margin:0 0 14px}table{width:100%;border-collapse:collapse;background:white}
th,td{padding:9px;text-align:left;border-bottom:1px solid #d3e2da}th{background:#e6f1eb}
footer{color:#36614d;margin-top:12px;font-size:14px}</style>
<main><small>DEVNOTE 27　/　代码重构　/　Edge 实测</small><h1>单会话删除：确认、归属与实际结果</h1>
<p>每行记录一次操作之后，目标会话、同归属消息和临时素材文件的状态。</p>
<table><thead><tr><th>操作</th><th>DELETE</th><th>会话</th><th>消息条数</th><th>素材文件</th>
<th>面板反馈</th></tr></thead><tbody></tbody></table><footer></footer></main>"""


async def capture(memory):
    app = FastAPI()
    app.include_router(chat.router)
    app.include_router(chat.global_chat_router)
    sample_files = {}
    for sid in ("a", "g"):
        rec = await registry.material_registry.attach(session_id=sid, name="draft.txt", content=b"sample")
        sample_files[sid] = registry.abs_from_rel(rec["rel_path"])
    src = (ROOT / "frontend/app.js").read_text(encoding="utf8")
    funcs = "\n".join(re.search(rf"^(?:async )?function {name}\(.*?^\}}", src, re.M | re.S).group()
                      for name in ("_sessionApiBase", "deleteChatSession"))

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://sample") as client, \
            async_playwright() as pw:
        browser = await pw.chromium.launch(channel="msedge")
        page = await browser.new_page(offline=True, viewport={"width": 930, "height": 500})
        await page.set_content(PAGE)
        requests = []

        async def send(path, method):
            assert method == "DELETE" and path in {"/projects/alpha/chat/sessions/a", "/chat/sessions/a",
                                                   "/chat/sessions/g"}
            response = await client.delete("/api" + path)
            requests.append(response.status_code)
            return response.status_code

        await page.expose_function("sendSample", send)
        await page.add_script_tag(content=funcs + """
            let currentProjectId, _currentChatSessionId, chatHistory=[], feedback;
            async function api(path, opts){ if(await sendSample(path, opts.method)!==200) throw Error('delete'); }
            async function loadChatSessions(){} function showChatWelcome(){feedback='欢迎页'}
            function showToast(msg){feedback=msg}
        """)
        for label, owner, sid, confirm, code, count, exists, expected_feedback in [
            ("项目：取消", "alpha", "a", False, None, 2, True, "保留当前会话"),
            ("全局：误删项目会话", None, "a", True, 404, 2, True, "删除失败"),
            ("项目：模拟数据库失败", "alpha", "a", True, 500, 2, True, "删除失败"),
            ("项目：解除故障后重试", "alpha", "a", True, 200, 0, False, "欢迎页"),
            ("全局：确认删除", None, "g", True, 200, 0, False, "欢迎页"),
        ]:
            async def handle(dialog):
                assert dialog.type == "confirm" and dialog.message == "删除此对话？"
                if confirm:
                    await dialog.accept()
                else:
                    await dialog.dismiss()

            page.once("dialog", handle)
            start = len(requests)
            if code == 500:
                await memory.execute("CREATE TRIGGER stop_sample BEFORE DELETE ON chat_messages "
                                     "BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END")
            active, feedback = await page.evaluate("""async ([owner,sid])=>{
                currentProjectId=owner; _currentChatSessionId=sid; feedback='保留当前会话';
                await deleteChatSession(sid); return [_currentChatSessionId,feedback];
            }""", [owner, sid])
            assert requests[start:] == ([] if code is None else [code])
            if code == 500:
                await memory.execute("DROP TRIGGER stop_sample")
            assert active == (sid if exists else None) and feedback == expected_feedback
            session = await memory.fetch_one("SELECT id FROM chat_sessions WHERE id=?", (sid,))
            msgs = await memory.fetch_one("SELECT COUNT(*) n FROM chat_messages WHERE session_id=? AND project_id=?",
                                          (sid, "alpha" if sid == "a" else "__global__"))
            file_exists = sample_files[sid].is_file()
            assert bool(session) == exists and file_exists == exists and msgs["n"] == count
            await page.locator("tbody").evaluate("""(body,row)=>{
                const tr=body.insertRow(); row.forEach(v=>tr.insertCell().textContent=v);
            }""", [label, code or "未发送", "保留" if session else "已删除", msgs["n"],
                   "保留" if file_exists else "已删除", feedback])
        kept = await memory.fetch_all("SELECT id FROM chat_messages ORDER BY id")
        assert [r["id"] for r in kept] == ["ma-keep", "wrong-a", "wrong-g"]
        await page.locator("footer").evaluate("(el,n)=>el.textContent='操作完成后，其他会话及归属不符的消息仍有 '+n+' 条。'",
                                              len(kept))
        await page.locator("main").screenshot(path=str(Path(__file__).with_suffix(".png")))
        await browser.close()
    print("Edge: cancel=0 requests; wrong owner=404; rollback=500; retry/global=200; 3 unrelated messages retained.")


async def main():
    memory = Database(":memory:")
    await memory.connect()
    try:
        await memory.init_tables()
        seed = ROOT / "backend/tests/api/fixtures/chat_session_deletion.sql"
        await memory._db.executescript(seed.read_text(encoding="utf8"))
        with TemporaryDirectory() as tmp, patch.object(registry, "MATERIALS_ROOT", Path(tmp)), \
                patch.object(db, "_db", memory._db), patch.object(db, "_write_lock", memory._write_lock):
            await capture(memory)
    finally:
        await memory.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
