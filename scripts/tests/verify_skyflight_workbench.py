"""从真实 ADS 项目卡和工单进入部署预览。只读取工单，在独立浏览器上下文试玩。"""
import argparse
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright


def start_game(frame, keyboard):
    canvas = frame.locator("canvas#game")
    canvas.wait_for(state="visible")
    frame.wait_for_function("window.__game?.state === 'ready'")
    # Canvas 节点存在仍可能只有白底；检查真实像素，再验证输入能驱动游戏。
    colors = canvas.evaluate("""c => {
        const data = c.getContext('2d').getImageData(0,0,c.width,c.height).data;
        const colors = new Set();
        for (let i=0; i<data.length; i+=76) colors.add(data[i]*65536+data[i+1]*256+data[i+2]);
        return colors.size;
    }""")
    assert colors > 8, f"画布只有 {colors} 种颜色"
    canvas.click()
    keyboard.press("Enter")
    frame.wait_for_function("window.__game.state === 'playing' && window.__game.bullets.length > 0")
    return colors


def verify(opts):
    origin = opts.base_url.rstrip("/")
    path = f"/api/projects/{opts.project}/preview/dev/index.html"
    entry = origin + path
    old_port = 8001 if urlsplit(origin).port != 8001 else 8000
    with sync_playwright() as w:
        browser = w.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1500, "height": 960})
        seen = []
        ctx.on("request", lambda req: seen.append(req.url) if "/preview/" in req.url else None)
        page = ctx.new_page()
        ctx.add_init_script("if(location.pathname === '/app') localStorage.setItem('ads.chat.fullscreen','0')")
        project = ctx.request.get(origin + f"/api/projects/{opts.project}").json()
        name = project.get("project", project)["name"]
        page.goto(origin + "/app", wait_until="domcontentloaded")
        page.get_by_role("button", name=name, exact=True).click()
        page.locator(f'[data-ticket-card-id="{opts.ticket}"]').click()
        stage = page.locator(".timeline-stage").filter(has=page.get_by_text("部署（Web）", exact=True)).last
        stage.wait_for()
        if "open" not in stage.get_attribute("class").split():
            stage.locator(".timeline-stage-header").click()
        link = stage.locator(".tl-preview-ext").last
        assert link.get_attribute("href") == entry
        assert any(entry in msg for msg in stage.locator(".log-message").all_text_contents())
        assert f"localhost:{old_port}" not in stage.inner_text()
        stage.locator(".tl-preview-btn").last.click()
        frame = page.locator("#mainWsWebFrame").element_handle().content_frame()
        embedded_colors = start_game(frame, page.keyboard)
        assert frame.url == page.locator("#mainWsWebUrlInput").input_value() == entry
        stage.locator(".tl-preview-btn").last.click()
        assert not frame.is_detached() and frame.evaluate("window.__game.state") == "playing"
        if opts.screenshot:
            page.screenshot(path=str(opts.screenshot))
        with page.expect_popup() as opened:
            link.click()
        popup = opened.value
        popup_colors = start_game(popup, popup.keyboard)
        assert popup.url == entry
        popup.close()

        # 来自旧日志的链接直接粘贴进地址栏，也必须到现有服务，保留参数与锚点。
        address = page.locator("#mainWsWebUrlInput")
        suffix = "?from=history#play"
        address.fill(f"http://localhost:{old_port}" + path + suffix)
        address.press("Enter")
        frame.wait_for_url(entry + suffix)
        frame.locator("#game").wait_for(state="visible")
        assert address.input_value() == entry + suffix
        page.locator("#mainWsWebBack").click()
        frame.wait_for_url(entry)
        assert address.input_value() == entry
        assert seen and all(url.startswith(origin + "/") for url in seen), seen
        print(f"部署预览通过：内嵌与新窗口均已开局并发射子弹，画布分别有 {embedded_colors}/{popup_colors} 种采样颜色。")
        print(f"旧地址和后退通过；{len(seen)} 次预览请求均使用 {origin}。")
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--project", required=True)
    parser.add_argument("--ticket", required=True)
    parser.add_argument("--screenshot", type=Path)
    verify(parser.parse_args())
