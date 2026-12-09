"""在本机已有的两个验收项目中检查画布；仅允许读取，可选保存工作台截图。"""
import argparse
import re
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import expect, sync_playwright

BASE = "http://127.0.0.1:8000"
GAME = "TK-20261128-572764"
DRAMA = "TK-20261128-7fb926"


def check(browser, name, tid, history, screenshots):
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, service_workers="block")
    page = ctx.new_page()
    page.set_default_timeout(10000)
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def allow_reads(route):
        req = route.request
        url = urlsplit(req.url)
        if url.hostname != "127.0.0.1" or url.port != 8000:
            return route.abort()
        if req.method not in ("GET", "HEAD"):
            return route.fulfill(status=200, json={})
        return route.continue_()

    ctx.route("**/*", allow_reads)
    page.add_init_script("localStorage.setItem('ads.chat.fullscreen','0')")
    page.goto(BASE + "/app", wait_until="domcontentloaded")
    page.locator(".project-open").filter(has_text=name).first.click()
    page.locator('[data-tab="canvas"]').click()
    canvas = page.locator("#tab-canvas")
    path = canvas.get_by_role("navigation",name="画布路径")
    search = canvas.get_by_role("searchbox")
    tools = canvas.get_by_role("button",name="画布工具")
    def open_tools():
        if tools.get_attribute("aria-expanded") != "true":
            tools.click()

    def check_area(nested=False):
        field=canvas.locator(".pc-field").bounding_box()
        bar=page.locator("#mainWsTabBar").bounding_box()
        top=bar["y"]+bar["height"]
        strip=canvas.locator(".pc-top").bounding_box()
        assert abs(strip["y"]-top)<=1 and 0<strip["height"]<=32, strip
        if nested:
            expect(path).to_be_visible()
            crumb=path.bounding_box()
            assert strip["y"]<=crumb["y"]<=strip["y"]+4 and 0<crumb["height"]<=32, crumb
        else:
            expect(path).to_have_count(0)
        assert abs(field["y"]-top-strip["height"])<=1, (field,bar)
        assert abs(field["width"]-bar["width"])<=1, (field,bar)
        expect(tools).to_be_in_viewport()
        expect(search).to_be_hidden()

    check_area()
    if history:
        expect(canvas.locator(".pc-node").filter(has_text="历史工单")).to_have_count(0)
        if screenshots:
            expect(canvas.locator('[data-key^="attachment:"]')).to_be_visible()
            page.screenshot(path=screenshots/"workbench-attachments.png")
        filename="弗罗多·巴金斯的自述_扩写版.md"
        source=canvas.locator('[data-key^="attachment:"]').filter(has_text=filename)
        camera=canvas.locator(".pc-world").evaluate("el => el.style.transform")
        source.locator("h4").dblclick()
        tab=page.locator("#mainWsTabs [role=tab]").filter(has_text=filename)
        reader=page.locator("#mainWsHost")
        expect(tab).to_have_class(re.compile(r"\bactive\b"))
        expect(page.locator(".pc-inspect[open]")).to_have_count(0)
        body=reader.locator(".main-ws-md")
        title="弗罗多·巴金斯的自述：魔戒远征记"
        expect(body.get_by_role("heading",level=1)).to_have_text(title)
        expect(body.get_by_role("heading",level=2).first).to_contain_text("第一章")
        expect(reader.get_by_role("button",name="文件树")).to_be_visible()
        expect(body).to_contain_text("我的名字是弗罗多")
        assert len(body.inner_text())>10000
        download=reader.get_by_role("link",name="下载附件")
        expect(download).to_have_attribute("download",filename)
        expect(download).to_have_attribute("href",re.compile(r"^/api/projects/PRJ-20261128-c09a24/canvas/attachments/.+\?download=true$"))
        if screenshots: page.screenshot(path=screenshots/"workbench-input.png")
        reader.get_by_role("button",name="源码",exact=True).click()
        expect(reader.locator(".main-ws-line-code").first).to_have_text("# "+title)
        reader.get_by_role("button",name="搜索",exact=True).click()
        find=reader.get_by_placeholder("在文件中查找…")
        find.fill("我的名字是弗罗多")
        find.press("Enter")
        expect(reader.locator(".main-ws-line.find-active")).to_contain_text("我的名字是弗罗多")
        find.press("Escape")
        reader.get_by_role("button",name="预览",exact=True).click()
        expect(body.get_by_role("heading",level=1)).to_have_text(title)
        pane=reader.locator(".main-ws-pane-body")
        pane.evaluate("el => el.scrollTo(0, 600)")
        expect(pane).to_have_js_property("scrollTop",600)
        page.locator("#mainWsPageTab").click()
        expect(source).to_be_visible()
        assert canvas.locator(".pc-world").evaluate("el => el.style.transform")==camera
        requirement=canvas.locator('[data-key^="req:"]').filter(has_text="弗罗多").first
        req_title=requirement.locator("h4").inner_text()
        requirement.locator("h4").dblclick()
        expect(path.locator('[aria-current="page"]')).to_have_text(req_title)
        if screenshots: page.screenshot(path=screenshots/"workbench-breadcrumbs.png")
        referenced=canvas.locator(".pc-lane").filter(has_text="引用的附件").get_by_text("查看附件")
        referenced.click()
        expect(tab).to_have_count(1)
        expect(tab).to_have_class(re.compile(r"\bactive\b"))
        expect(pane).to_have_js_property("scrollTop",600)
        tab.locator(".main-ws-tab-close").click()
        expect(tab).to_have_count(0)
        expect(referenced).to_be_visible()
        path.get_by_role("button",name="项目总览").click()
        expect(path).to_have_count(0)
        open_tools()
        expect(canvas.get_by_label("包含回收站")).not_to_be_checked()
        canvas.get_by_label("包含回收站").check()
        expect(canvas.get_by_label("包含回收站")).to_be_checked()

    def locate(key):
        open_tools()
        search.fill(key)
        canvas.locator(".pc-results button").first.click()
        node = canvas.locator(".pc-selected")
        expect(node).to_have_attribute("data-key",key)
        return node

    open_tools()
    search.fill(tid)
    canvas.locator(".pc-results button").first.click()
    card = canvas.locator(".pc-selected")
    expect(card).to_have_attribute("data-key","ticket:"+tid)
    if not history:
        open_tools()
        canvas.get_by_role("button", name="查看需求", exact=True).click()
        page.locator("#drawerBody .canvas-locate-btn").click()
        expect(card).to_have_attribute("data-key",re.compile("^req:"))
        card = locate("ticket:"+tid)
    card.locator("h4").dblclick()
    expect(canvas.locator('[data-key^="stage:"]').first).to_be_visible()
    if history:
        expect(canvas.locator('[data-key^="job:"]')).to_have_count(5)
    else:
        stage=locate("stage:development")
        stage.locator("h4").dblclick()
        expect(stage.get_by_text("展开记录")).to_be_visible()
        stage.locator("h4").dblclick()
        expect(stage.get_by_text("收起记录")).to_be_visible()
        stage.get_by_text("查看现行流程").click()
        page.locator("#flowContent .canvas-located").get_by_text("定位到画布").click()
        expect(canvas.locator(".pc-selected")).to_have_attribute("data-key","stage:development")
        expect(canvas.locator(".pc-selected").get_by_text("收起记录")).to_be_visible()
        expect(canvas.locator('[data-key^="event:"]').first).to_be_visible()
    open_tools()
    canvas.get_by_role("button",name="产物",exact=True).click()
    expect(path.locator('[aria-current="page"]')).to_contain_text(" · 产物")
    if history:
        for aid, selector in [("ART-20261128-d85dc5","img"), ("ART-20261128-e50dcd","video")]:
            card=locate("art:"+aid)
            thumb=card.locator(".pc-preview-face img")
            expect(thumb).to_be_visible()
            if selector=="video":
                expect(thumb).to_have_attribute("src",re.compile("^data:image/jpeg"))
            card.locator("h4").dblclick()
            modal=page.locator(".pc-inspect[open]")
            media=modal.locator(selector)
            expect(media).to_be_visible()
            media.evaluate("(e) => new Promise((resolve,reject) => {if(e.naturalWidth || e.readyState>=1)return resolve(); e.addEventListener(e.tagName==='IMG'?'load':'loadedmetadata',resolve,{once:true});e.addEventListener('error',reject,{once:true})})")
            if screenshots and selector=="img":
                page.screenshot(path=screenshots/"workbench-drama.png")
            modal.get_by_text("关闭").click()
    else:
        key=canvas.locator('[data-key^="preview:"]').get_attribute("data-key")
        card=locate(key)
        with page.expect_popup() as opened:
            card.locator("h4").dblclick()
        preview=opened.value
        expect(preview).to_have_url(BASE+key.removeprefix("preview:"))
        preview.close()
        if screenshots:
            page.screenshot(path=screenshots/"workbench-game.png")
    key=card.get_attribute("data-key")
    card.get_by_text("定位到工单").click()
    if history:
        trash=page.locator("#ticketTrashDialog[open]")
        entry=trash.locator(".canvas-located")
        expect(entry).to_have_attribute("data-ticket-id",tid)
        expect(trash.locator("input:checked")).to_have_count(0)
        entry.get_by_text("定位到画布").click()
    else:
        expect(page.locator("#tab-board")).to_be_visible()
        expect(page.locator(".ticket-card.canvas-located")).to_have_attribute("data-ticket-card-id",tid)
        page.locator("#drawerBody .canvas-locate-btn").click()
    expect(canvas.locator(".pc-selected")).to_have_attribute("data-key",key)
    if not history:
        page.set_viewport_size({"width":430,"height":840})
        check_area(nested=True)
        open_tools()
        expect(search).to_be_in_viewport()
        search.press("Escape")
        expect(search).to_be_hidden()
        expect(canvas.get_by_role("button",name="适配")).to_be_in_viewport()
        canvas.get_by_role("button",name="适配").click()
        parent=path.get_by_role("button").nth(1)
        parent_name=parent.inner_text()
        parent.click()
        expect(path.locator('[aria-current="page"]')).to_have_text(parent_name)
        path.get_by_role("button",name="项目总览").click()
        check_area()
    assert not errors, errors
    ctx.close()
    print(name,"OK",flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots",type=Path)
    out=parser.parse_args().screenshots
    if out:out.mkdir(exist_ok=True,parents=True)
    with sync_playwright() as p:
        browser=p.chromium.launch(channel="chrome", headless=True)
        check(browser,"WebRacing3D",GAME,False,out)
        check(browser,"弗罗多自述",DRAMA,True,out)
        browser.close()
