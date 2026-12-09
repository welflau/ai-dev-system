"""截取工作台的真实组件。只启动本地静态样本服务，所有业务接口均为示例。"""
import json
import os
from pathlib import Path
import socket
import subprocess
import time
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
PROJECT = "/api/projects/smoke-p"
TID = "TK-000001"
GROUPS = [{"key": "arch", "name": "方案设计", "icon": "📝"},
          {"key": "dev", "name": "开发实现", "icon": "💻"}]


def record(number, stage, action, message):
    arch = stage == "architecture"
    return {"id": str(number), "ticket_id": TID, "_type": "log", "_tier": "primary",
            "_stage": stage, "_stage_name": "架构设计" if arch else "代码开发",
            "_stage_group": "arch" if arch else "dev", "agent_type": "ArchitectAgent" if arch else "DevAgent",
            "level": "info", "action": action, "detail": json.dumps({"message": message}, ensure_ascii=False),
            "created_at": f"2026-11-27T10:0{number}:00"}


def capture(browser, base, mode):
    linked = mode == "applied"
    initialized = mode != "off"
    ticket = {"id": TID, "project_id": "smoke-p", "title": "记住上次打开的项目",
              "status": "development_in_progress", "type": "feature", "priority": 2, "dependencies": "[]",
              "openspec_stage": "applied" if linked else None, "openspec_action":"openspec_apply" if linked else None, "logs": [], "artifacts": [],
              "created_at": "2026-11-27T10:00:00"}
    logs = [record(1, "architecture", "assign", "架构设计"),
            record(2, "development", "assign", "开发任务已分配")]
    if linked:
        logs.insert(1, record(1, "architecture", "openspec_propose", "提案完成"))
        logs[1]["id"] = "proposal"
        logs.extend([record(3, "development", "openspec_apply_started", "按 tasks.md 实施"),
                     record(4, "development", "openspec_apply", "本单实施完成")])
        logs[-1]["detail"] = json.dumps({"message":"本单实施完成","files":["src/recent-project.ts"]},ensure_ascii=False)
    files = {k: {"path": k+".md", "content": "# "+v} for k, v in
             [("proposal","记住上次打开的项目"),("specs","恢复项目"),("design","保存项目标识"),("tasks","任务清单")]} if linked else {}
    if linked:
        files["tasks"]["content"] = "- [x] 保存最近项目\n- [x] 恢复项目"
    data = {PROJECT+"/board": {"board": {"in_progress": [ticket]}}, PROJECT+"/tickets/"+TID: ticket,
            PROJECT+"/openspec/status": {"initialized": initialized},
            PROJECT+"/openspec/ticket/"+TID+"/specs": {"openspec_stage": ticket["openspec_stage"], "files": files},
            "/api/tickets/"+TID+"/timeline": {"timeline": logs, "stage_groups": GROUPS}}
    page = browser.new_page(viewport={"width": 1480, "height": 1060}, device_scale_factor=1, timezone_id="Asia/Shanghai")
    try:
        from urllib.parse import urlsplit
        def route(r):
            path = urlsplit(r.request.url).path
            if not r.request.url.startswith(base+"/"):
                r.abort()
            elif path in data:
                r.fulfill(json=data[path])
            else:
                r.continue_()
        page.route("**/*", route)
        page.add_init_script("localStorage.setItem('ads.chat.fullscreen','0')")
        page.goto(base+"/app", wait_until="domcontentloaded")
        page.locator("#projectGrid .project-card").click()
        card = page.locator(".ticket-card").filter(has_text=ticket["title"]).first
        expect(card.locator(".openspec-stamp-mini")).to_have_count(int(linked))
        card.screenshot(path=str(OUT/(mode+"-card.png")), animations="disabled")
        card.click()
        tree = page.locator("#unifiedTimeline")
        expect(tree.locator(".timeline-stage")).to_have_count(2)
        expect(tree.locator(".ts-name")).to_have_text(["架构设计", "代码开发"])
        expect(tree.locator(".log-item.layer-spec")).to_have_count(2 if linked else 0)
        expect(page.locator(".tlb-spec .tlb-node")).to_have_count(4 if initialized else 0)
        expect(page.locator("#drawerBody .openspec-stamp-mini")).to_have_count(int(linked))
        if initialized and not linked:
            expect(page.locator(".tlb-spec .tlb-pending")).to_have_count(4)
        header = page.locator(".three-layer-bar" if initialized else ".cap-banner")
        header.screenshot(path=str(OUT/(mode+"-header.png")), animations="disabled")
        if linked:
            panel = page.locator("#openspecPanel")
            expect(panel).to_be_visible()
            panel.screenshot(path=str(OUT/"applied-docs.png"), animations="disabled")
        elif initialized:
            expect(page.locator("#openspecPanel")).to_contain_text("本单暂无规范记录")
        else:
            expect(page.locator("#openspecPanel")).to_be_hidden()
        tree.locator(".timeline-stage-header").first.click()
        expect(tree.locator(".timeline-stage.open")).to_have_count(2)
        tree.screenshot(path=str(OUT/(mode+"-tree.png")), animations="disabled")
        print(mode, "two SOP stages;", 2 if linked else 0, "OpenSpec events")
    finally:
        page.close()


if __name__ == "__main__":
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    server = subprocess.Popen(["node", "scripts/frontend/fixture-server.mjs"], cwd=ROOT,
                              env={**os.environ, "ADS_SMOKE_PORT": str(port)})
    try:
        for n in range(50):
            if server.poll() is not None:
                raise RuntimeError("样本服务启动失败")
            try:
                with urlopen(base+"/app", timeout=1):
                    break
            except OSError:
                time.sleep(.1)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            for mode in ["off", "applied", "empty"]:
                capture(browser, base, mode)
            browser.close()
    finally:
        server.terminate()
        server.wait()
