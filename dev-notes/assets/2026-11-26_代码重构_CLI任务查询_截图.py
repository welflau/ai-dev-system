"""用 Edge 显示产品前端读到的任务样本。HTTP 只走 ASGI，SQLite 只读，不启动任务。"""
import asyncio
import re
import sys
from pathlib import Path
from unittest.mock import patch

import aiosqlite
import httpx
from fastapi import FastAPI
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
with patch("dotenv.load_dotenv"), patch("dotenv.dotenv_values", return_value={}):
    from api import chat
    from database import db

PAGE = """<!doctype html><meta charset="utf-8"><style>
*{box-sizing:border-box}body{margin:0;font:16px/1.55 "Microsoft YaHei",sans-serif;color:#203d37;background:#f4f8f6}
main{padding:22px 28px;border-top:6px solid #27715e}small,footer{color:#396b58}h1{font-size:26px;margin:6px 0}
p{margin:3px 0 14px}table{width:100%;border-collapse:collapse;background:#fff}td,th{text-align:left;padding:8px 10px;
border-bottom:1px solid #d5e2db}th{background:#e6f0eb}td:last-child{white-space:pre-line}footer{margin-top:13px}
</style><main><small>DEVNOTE 29　/　代码重构　/　Edge 运行记录</small><h1>项目和全局面板：列表状态与历史详情</h1>
<p>列表合并实时进度与历史记录；清空前端任务缓存后，同一条任务的详情由后端重新读取。</p>
<table><thead><tr><th>归属</th><th>读取位置</th><th>任务标题</th><th>状态</th><th>输出</th></tr></thead>
<tbody></tbody></table><div hidden id="tasksPanelOutput"></div><footer></footer></main>"""


async def capture():
    app = FastAPI()
    app.include_router(chat.router)
    app.include_router(chat.global_chat_router)
    src = (ROOT / "frontend/app.js").read_text(encoding="utf8")
    funcs = "\n".join(re.search(rf"^async function {n}\(.*?^\}}", src, re.M | re.S).group()
                      for n in ("_syncRunningCliTasksForProject", "_selectTaskItem"))
    project, global_ = "/api/projects/alpha/chat/cli-tasks", "/api/chat/cli-tasks"
    allowed = [project, project + "/notes", global_, global_ + "/memo"]
    observed = []
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://sample") as c, \
            async_playwright() as pw:
        browser = await pw.chromium.launch(channel="msedge")
        page = await browser.new_page(offline=True, viewport={"width": 940, "height": 540})
        await page.set_content(PAGE)

        async def read(path):
            assert path in allowed
            r = await c.get(path)
            assert r.status_code == 200
            observed.append(path)
            return r.json()

        await page.expose_function("readSample", read)
        await page.add_script_tag(content=funcs + """
            let currentProjectId, _cliActiveTaskId, _CLI_TASKS_MEM={}, _TASKS_BY_ID={};
            const api=path=>readSample('/api'+path);
            window.fetch=async path=>({json:()=>readSample(path)});
            function _updateRunningTasksPill(){}
            function _renderCliTaskOutput(id,el){el.textContent=_CLI_TASKS_MEM[id].output}
        """)
        for owner, chosen, expected in [
            ("alpha", "notes", [("项目草稿", "running", "实时进度"), ("项目笔记", "success", "一行\n二行"),
                                 ("项目笔记", "running", "一行\n二行")]),
            (None, "memo", [("全局备忘", "success", "已归档"), ("全局备忘", "success", "已归档")]),
        ]:
            rows = await page.evaluate("""async ([pid,id])=>{
                currentProjectId=pid; _CLI_TASKS_MEM={};
                await _syncRunningCliTasksForProject(pid);
                const rows=Object.values(_CLI_TASKS_MEM).map(t=>[t.title,t.status,t.output]);
                _CLI_TASKS_MEM={};
                await _selectTaskItem({type:'cli_task',id});
                const d=_CLI_TASKS_MEM[id]; rows.push([d.title,d.status,document.querySelector('#tasksPanelOutput').textContent]);
                return rows;
            }""", [owner, chosen])
            assert list(map(tuple, rows)) == expected
            for i, row in enumerate(rows):
                await page.locator("tbody").evaluate("""(b,vals)=>{const tr=b.insertRow();
                    vals.forEach(v=>tr.insertCell().textContent=v)}""",
                    [owner or "全局", "详情" if i == len(rows)-1 else "列表", *row])
        assert observed == allowed
        await page.locator("footer").evaluate("(e,n)=>e.textContent='本次实际 GET：'+n+' 次，均返回 200。'", len(observed))
        await page.locator("main").screenshot(path=str(Path(__file__).with_suffix(".png")))
        await browser.close()
    print("Edge: both scoped lists and both cold-cache details rendered from four successful GETs.")


async def main():
    async with aiosqlite.connect(":memory:") as conn:
        conn.row_factory = aiosqlite.Row
        seed = ROOT / "backend/tests/api/fixtures/chat_cli_task_reads.sql"
        await conn.executescript(seed.read_text(encoding="utf8"))
        await conn.execute("PRAGMA query_only=ON")
        live = {"id": "draft", "type": "cli_task", "project_id": "alpha", "session_key": "scene",
                "status": "running", "output_lines": ["实时进度"], "duration_ms": 9}
        with patch.object(db, "_db", conn), patch.dict(chat._CLI_TASKS, {"draft": live}, clear=True):
            await capture()


if __name__ == "__main__":
    asyncio.run(main())
