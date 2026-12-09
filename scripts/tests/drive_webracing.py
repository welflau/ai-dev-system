"""驾驶 ADS 工单的真实游戏：读取赛道中心线导航，只通过键盘操控车辆。"""
import argparse
import json
import math
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright


def track_from_source(repo):
    # 只读取工单赛道的几何数据；开车、计时和过线判断由预览中运行的游戏完成。
    program = "import { track } from './race/physics.ts'; console.log(JSON.stringify(track))"
    path = json.loads(subprocess.check_output(["node", "--experimental-strip-types",
                      "--input-type=module", "-e", program], cwd=repo))
    assert len(path) > 8, "工单未导出闭合赛道中心线"
    return {"path": path}


def xy(obj):
    return (obj["x"], obj["z"])


def turn(a, b):
    return math.atan2(a[0]*b[1]-a[1]*b[0], a[0]*b[0]+a[1]*b[1])


def delta(a, b):
    return b[0]-a[0], b[1]-a[1]


def magnitude(v):
    return math.hypot(*v)


def snapshot(page):
    return page.evaluate("typeof window.__race === 'function' ? window.__race() : window.__race")


def check_start_screen(page):
    title = page.locator("#overlay h1").bounding_box()
    button = page.locator("#start-btn").bounding_box()
    assert title and button and title["width"] > title["height"], ("标题被挤成竖排", title)
    assert button["y"] >= title["y"] + title["height"], ("标题与开赛按钮挤在一行", title, button)
    assert page.locator("#scene").evaluate("c => c.width > 0 && c.height > 0 && !!c.getContext('webgl2')")
    print(f"WebGL2 开局画面：标题 {title['width']:.0f}×{title['height']:.0f}，开赛按钮位于标题下方。")


def observe(page, url):
    errors = []
    origin = urlsplit(url)[:2]
    def check_request(route):
        target = urlsplit(route.request.url)
        if target.scheme in ("http", "https") and target[:2] != origin:
            errors.append(f"加载了外部依赖：{route.request.url}")
            route.abort()
        else:
            route.continue_()
    page.route("**/*", check_request)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("response", lambda r: errors.append(f"{r.status} {r.url}") if r.status >= 400 else None)
    return errors


def touch_drive(browser, args):
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    page = ctx.new_page()
    errors = observe(page, args.url)
    page.goto(args.url, wait_until="load")
    check_start_screen(page)
    page.locator(args.start).first.tap(force=True)
    def center(selector, finger):
        box = page.locator(selector).first.bounding_box()
        assert box and box["width"] >= 30 and box["height"] >= 30, selector
        x, y = box["x"] + box["width"]/2, box["y"] + box["height"]/2
        assert 0 < x < 390 and 0 < y < 844, (selector, box)
        return {"x": x, "y": y, "id": finger}
    gas, right = center("#touch-throttle", 1), center("#touch-right", 2)
    cdp = ctx.new_cdp_session(page)
    def fingers(kind, points):
        cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})
    start = xy(snapshot(page)["position"])
    fingers("touchStart", [gas])
    page.wait_for_function("window.__race.speed > 0.5", timeout=10000)
    page.wait_for_timeout(350)
    before = xy(snapshot(page)["position"])
    fingers("touchStart", [gas, right])
    page.wait_for_timeout(850)
    after = xy(snapshot(page)["position"])
    fingers("touchEnd", [])
    assert math.dist(before, after) > .1 and abs(turn(delta(start, before), delta(before, after))) > .01, (start,before,after)
    if args.mobile_screenshot:
        page.screenshot(path=str(args.mobile_screenshot))
    assert not errors, errors
    ctx.close()
    print("390×844 竖屏：同时按住油门和右转，车辆位置及行驶方向均改变。")


def workbench(browser, args):
    origin = args.url.split("/api/projects/")[0]
    project = args.url.split("/api/projects/")[1].split("/")[0]
    ctx = browser.new_context(viewport={"width": 1500, "height": 960})
    ctx.add_init_script("if(location.pathname==='/app')localStorage.setItem('ads.chat.fullscreen','0')")
    name = ctx.request.get(f"{origin}/api/projects/{project}").json()["name"]
    page = ctx.new_page()
    page.goto(origin + "/app", wait_until="domcontentloaded")
    page.get_by_role("button", name=name, exact=True).click()
    page.locator(f'[data-ticket-card-id="{args.ticket}"]').click()
    stage = page.locator(".timeline-stage").filter(has=page.get_by_text("部署（Web）", exact=True)).last
    stage.wait_for()
    if "open" not in stage.get_attribute("class").split():
        stage.locator(".timeline-stage-header").click()
    stage.locator(".tl-preview-btn").last.click()
    frame = page.locator("#mainWsWebFrame").element_handle().content_frame()
    frame.locator("#start-btn").click()
    page.keyboard.down("ArrowUp")
    try:
        frame.wait_for_function("window.__race?.state==='racing' && window.__race.speed > 1")
    finally:
        page.keyboard.up("ArrowUp")
    assert frame.url == args.url, frame.url
    print("从 ADS 原项目卡与工单部署时间轴打开内嵌试玩，键盘加速通过。")
    ctx.close()


def drive(page, world, screenshot=None):
    points = list(map(xy, world["path"]))
    if points[-1] == points[0]:
        points.pop()
    n = len(points)
    def nearest(p):
        return min(range(n), key=lambda i: math.dist(points[i], p))
    held = set()
    def inputs(*keys):
        new = set(keys)
        for k in held - new:
            page.keyboard.up(k)
        for k in new - held:
            page.keyboard.down(k)
        held.clear()
        held.update(new)
    def read():
        return page.evaluate("typeof window.__race === 'function' ? window.__race() : window.__race")
    def advance(frames):
        page.evaluate("n => window.__verifyFrames(n)", frames)
        return read()

    inputs("w")
    initial = read()
    a = xy(initial["position"])
    vehicle = advance(32)
    pos = xy(vehicle["position"])
    forward = delta(a, pos)
    assert magnitude(forward) > .05, ("油门未移动车辆", initial, vehicle)
    inputs("w", "d")
    b = xy(advance(5)["position"])
    pos = xy(advance(4)["position"])
    heading = delta(b, pos)
    steer_sign = 1 if turn(forward, heading) > 0 else -1
    assert abs(turn(forward, heading)) > .002, "右转没有改变实际行驶方向"
    i = nearest(a)
    step = 1 if magnitude(delta(points[i], points[(i+1) % n])) and sum(
        u*v for u,v in zip(forward, delta(points[i], points[(i+1) % n]))) >= 0 else -1
    marks = set()
    travelled = 0
    max_speed = 0
    for _ in range(2000):
        speed = magnitude(heading) / (.025 * 4)
        i = nearest(pos)
        # Look ahead by physical distance rather than number of track samples.
        j = i
        distance = 0
        for _ in range(n):
            nxt = (j + step) % n
            distance += math.dist(points[j], points[nxt])
            j = nxt
            if distance > max(4, min(16, 2 + speed * .60)):
                break
        error = turn(heading, delta(pos, points[j]))
        keys = []
        if speed < max(5., 15.-abs(error)*6.):
            keys.append("w")
        if abs(error) > .055:
            keys.append("d" if steer_sign * error > 0 else "a")
        inputs(*keys)
        vehicle = advance(4)
        nxt = xy(vehicle["position"])
        movement = delta(pos, nxt)
        if magnitude(movement) > .00001:
            heading = movement
        travelled += magnitude(movement)
        pos = nxt
        max_speed = max(max_speed, float(vehicle["speed"]))
        marks.add(str(vehicle.get("checkpoint")))
        if screenshot and vehicle.get("checkpoint", 0) >= 1 and vehicle["state"] == "racing":
            page.screenshot(path=str(screenshot))
            screenshot = None
        if vehicle.get("lap", 0) > initial.get("lap", 0) or vehicle["state"] in ("finished", "result", "completed"):
            inputs()
            return vehicle, travelled, max_speed, marks
    inputs()
    raise AssertionError(("未在 200 秒模拟时间内完成有效圈", vehicle, travelled, marks))


def run(args):
    world = track_from_source(args.repo)
    with sync_playwright() as w:
        browser = w.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 900, "height": 560})
        errors = observe(page, args.url)
        # 固定动画时钟；不写任何游戏状态。键盘事件仍由 Chromium 派发。
        page.add_init_script("""let t=0, seq=0, callbacks=new Map();
          performance.now=()=>t;
          window.requestAnimationFrame=f=>{callbacks.set(++seq,f);return seq};
          window.cancelAnimationFrame=id=>callbacks.delete(id);
          window.__verifyFrames=n=>{for(let i=0;i<n;i++){t+=25;
            let batch=callbacks;callbacks=new Map();for(const f of batch.values())f(t);}};""")
        page.goto(args.url, wait_until="load")
        page.evaluate("window.__verifyFrames(2)")
        check_start_screen(page)
        page.locator(args.start).first.click(force=True)
        assert snapshot(page)["state"] == "racing"
        vehicle, distance, speed, checkpoints = drive(page, world, args.screenshot)
        assert vehicle["state"] == "finished" and len(checkpoints) > 1, (vehicle, checkpoints)
        best = page.evaluate("localStorage.getItem('webr3d.bestLap')")
        assert best is not None and float(best) > 0, ("未保存最佳圈速", best)
        # Use the visible finish action, then drive backwards across the start area.
        page.locator("#start-btn").click(force=True)
        before_reverse = snapshot(page)
        assert before_reverse["state"] == "racing" and before_reverse["checkpoint"] == 0
        page.keyboard.down("s")
        page.evaluate("window.__verifyFrames(90)")
        page.keyboard.up("s")
        reversed_state = snapshot(page)
        assert reversed_state["state"] == "racing" and reversed_state["checkpoint"] == 0
        assert reversed_state["speed"] < 0 and math.dist(xy(reversed_state["position"]),
                                                        xy(before_reverse["position"])) > 1
        page.locator("#reset-btn").click(force=True)
        reset = snapshot(page)
        assert reset["state"] == "ready" and abs(reset["speed"]) < .001, reset
        page.reload(wait_until="load")
        assert page.evaluate("localStorage.getItem('webr3d.bestLap')") == best
        print(f"重开、倒车不计圈、归零通过；刷新保留最佳 {float(best):.2f} 秒。")
        assert not errors, errors
        print(f"真实键盘驾驶完成：行驶距离 {distance:.1f}，最高速度 {speed:.1f}，"
              f"检查点读数 {sorted(checkpoints)}，完赛快照 {vehicle}")
        touch_drive(browser, args)
        if getattr(args, "ticket", None):
            workbench(browser, args)
        browser.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", type=Path, required=True)
    ap.add_argument("--url", required=True)
    ap.add_argument("--start", default="button:has-text('开始')")
    ap.add_argument("--screenshot", type=Path)
    ap.add_argument("--mobile-screenshot", type=Path)
    ap.add_argument("--ticket", help="在最终部署后额外验证工作台工单的内嵌试玩入口")
    run(ap.parse_args())
