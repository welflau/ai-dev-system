"""Edge 执行产品的清空函数；请求转到进程内 ASGI，只使用内存库与临时素材。"""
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
*{box-sizing:border-box}body{margin:0;font:16px/1.6 "Microsoft YaHei",sans-serif;background:#f5f9f7;color:#233c38}
main{border-top:6px solid #276958;padding:22px 28px}small,footer{color:#39685b}h1{font-size:26px;margin:6px 0}
p{margin:4px 0 13px}table{width:100%;border-collapse:collapse;background:white}
td,th{text-align:left;padding:10px 8px;border-bottom:1px solid #d3e2da}th{background:#e6f1eb}
footer{margin-top:14px;font-size:14px}</style><main><small>DEVNOTE 28　/　代码重构　/　Edge 实测</small>
<h1>清空会话：失败整批保留，重试只清当前归属</h1>
<p>两个归属栏依次显示剩余的会话数、同归属消息数、临时素材文件数。</p>
<table><thead><tr><th>面板操作</th><th>HTTP</th><th>返回 deleted</th><th>项目 alpha</th><th>全局</th>
<th>面板反馈</th></tr></thead><tbody></tbody></table><footer></footer></main>"""


async def capture(memory):
    app = FastAPI()
    app.include_router(chat.router)
    app.include_router(chat.global_chat_router)
    files = {}
    for sid in ("a", "a-keep", "default_global", "g"):
        rec = await registry.material_registry.attach(session_id=sid, name="draft.txt", content=b"sample")
        files[sid] = registry.abs_from_rel(rec["rel_path"])

    async def remaining(owner, targets):
        sessions = await memory.fetch_one("SELECT COUNT(*) n FROM chat_sessions WHERE project_id IS ?", (owner,))
        messages = await memory.fetch_one("SELECT COUNT(*) n FROM chat_messages WHERE project_id=? "
                                          "AND session_id IN (?,?)", (owner or "__global__", *targets))
        return (sessions["n"], messages["n"], sum(files[s].is_file() for s in targets))

    src = (ROOT / "frontend/app.js").read_text(encoding="utf8")
    funcs = "\n".join(re.search(rf"^(?:async )?function {name}\(.*?^\}}", src, re.M | re.S).group()
                      for name in ("_sessionApiBase", "deleteAllChatSessions"))
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://sample") as client, async_playwright() as pw:
        browser = await pw.chromium.launch(channel="msedge")
        page = await browser.new_page(offline=True, viewport={"width": 960, "height": 520})
        await page.set_content(PAGE)
        requests = []

        async def send(path, method):
            assert method == "DELETE" and path in {"/projects/alpha/chat/sessions/all", "/chat/sessions/all"}
            response = await client.delete("/api" + path)
            count = response.json()["deleted"] if response.is_success else None
            requests.append((path, response.status_code, count))
            return response.status_code

        await page.expose_function("sendSample", send)
        await page.add_script_tag(content=funcs + """
            let currentProjectId, _currentChatSessionId, chatHistory=[], feedback;
            async function api(path,opts){if(await sendSample(path,opts.method)!==200)throw Error('clear')}
            function showChatWelcome(){feedback='欢迎页'} function showToast(msg){feedback=msg}
            async function loadChatSessions(){}
        """)
        initial_p, initial_g, empty = (2, 3, 2), (2, 1, 2), (0, 0, 0)
        for label, owner, code, count, expected_p, expected_g, expected_feedback in [
            ("项目：取消确认", "alpha", None, None, initial_p, initial_g, "保持原状"),
            ("项目：模拟中途失败", "alpha", 500, None, initial_p, initial_g, "清空失败"),
            ("项目：解除故障后重试", "alpha", 200, 2, empty, initial_g, "欢迎页"),
            ("项目：再次清空", "alpha", 200, 0, empty, initial_g, "欢迎页"),
            ("全局：确认清空", None, 200, 2, empty, empty, "欢迎页"),
        ]:
            async def handle(dialog):
                assert dialog.type == "confirm" and dialog.message == "清空全部历史对话？此操作不可恢复。"
                if code is None:
                    await dialog.dismiss()
                else:
                    await dialog.accept()

            if code == 500:
                await memory.execute("CREATE TRIGGER stop_sample BEFORE DELETE ON chat_sessions WHEN OLD.id='a-keep' "
                                     "BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END")
            start = len(requests)
            page.once("dialog", handle)
            feedback = await page.evaluate("""async owner=>{
                currentProjectId=owner; feedback='保持原状'; await deleteAllChatSessions(); return feedback;
            }""", owner)
            if code == 500:
                await memory.execute("DROP TRIGGER stop_sample")
            path = "/projects/alpha/chat/sessions/all" if owner else "/chat/sessions/all"
            assert requests[start:] == ([] if code is None else [(path, code, count)])
            project = await remaining("alpha", ("a", "a-keep"))
            global_ = await remaining(None, ("default_global", "g"))
            assert (project, global_, feedback) == (expected_p, expected_g, expected_feedback)
            http, deleted = (requests[-1][1:] if len(requests) > start else ("未发送", None))
            await page.locator("tbody").evaluate("""(el,row)=>{const tr=el.insertRow();
                row.forEach(v=>tr.insertCell().textContent=v)}""",
                [label, http, "—" if deleted is None else deleted, " / ".join(map(str, project)),
                 " / ".join(map(str, global_)), feedback])
        kept = await memory.fetch_all("SELECT id FROM chat_messages ORDER BY id")
        assert [r["id"] for r in kept] == ["wrong-a", "wrong-g"]
        await page.locator("footer").evaluate("(el,n)=>el.textContent='另有 '+n+' 条归属不符的历史消息保留。'", len(kept))
        await page.locator("main").screenshot(path=str(Path(__file__).with_suffix(".png")))
        await browser.close()
    print("Edge: cancel, rollback, retry=2, repeat=0, global=2; files and message scopes verified.")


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
