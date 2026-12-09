"""固定 SPA 入口的 HTTP 行为；只切换临时首页，不启动应用生命周期。"""
from hashlib import sha256
from pathlib import Path

import httpx
import pytest
import pytest_asyncio

import main
from api import frontend_pages


CACHE = "no-cache, no-store, must-revalidate"
HTML = "<!doctype html><title>测试首页</title>".encode()
pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def pages(tmp_path, monkeypatch):
    monkeypatch.setattr(frontend_pages, "frontend_dir", tmp_path)
    transport = httpx.ASGITransport(app=main.app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, tmp_path


@pytest.mark.parametrize("url", ["/app", "/app/", "/app/reports/detail.html?tab=overview"])
async def test_entry_and_nested_routes_serve_the_same_index(pages, url):
    client, root = pages
    (root / "index.html").write_bytes(HTML)
    (root / "reports").mkdir()
    (root / "reports" / "detail.html").write_text("other page", encoding="utf8")
    response = await client.get(url, follow_redirects=False)
    assert response.status_code == 200 and response.content == HTML
    assert response.headers["content-type"].split(";")[0] == "text/html"
    assert response.headers["cache-control"] == CACHE


async def test_deep_link_preserves_file_response_range(pages):
    client, root = pages
    (root / "index.html").write_bytes(HTML)
    response = await client.get("/app/projects/demo", headers={"Range": "bytes=0-8"})
    assert response.status_code == 206 and response.content == HTML[:9]
    assert response.headers["content-range"] == f"bytes 0-8/{len(HTML)}"


async def test_only_changed_local_asset_gets_a_new_url_including_deep_links_and_ranges(pages):
    client, root = pages
    template = ('<link href="/static/s.css"><script src="/static/app.js"></script>'
                '<script type="importmap">{"imports":{"ads/ui":"/static/ui.mjs"}}</script>'
                '<script src="https://example.org/x.js"></script>')
    (root / "index.html").write_text(template, encoding="utf8")
    (root / "s.css").write_bytes(b"css")
    (root / "ui.mjs").write_bytes(b"export {}")
    style_version = sha256(b"css").hexdigest()[:16]
    for script in (b"first", b"updated JS"):
        (root / "app.js").write_bytes(script)
        expected = template.replace("ui.mjs", "ui.mjs?v=" + sha256(b"export {}").hexdigest()[:16]).replace("s.css", "s.css?v=" + style_version).replace(
            "app.js", "app.js?v=" + sha256(script).hexdigest()[:16])
        assert (await client.get("/app/projects/demo")).text == expected
        response = await client.get("/app", headers={"Range": "bytes=0-32"})
        assert response.status_code == 206 and response.text == expected[:33]
    assert (root / "index.html").read_text(encoding="utf8") == template


async def test_module_dependency_uses_one_version_for_entry_and_relative_imports(pages):
    client, root = pages
    (root / "app.js").write_bytes(b"export const build = 1")
    template = ('<script type="importmap">{"imports":{"/static/app.js": "/static/app.js"}}</script>'
                '<script type="module" src="/static/app.js"></script>')
    (root / "index.html").write_text(template, encoding="utf8")
    for source in (b"export const build = 1", b"export const build = 2"):
        (root / "app.js").write_bytes(source)
        text = (await client.get("/app/projects/nested")).text
        expected = "/static/app.js?v=" + sha256(source).hexdigest()[:16]
        assert text.count(expected) == 2
        assert '"/static/app.js": ' in text


@pytest.mark.parametrize("url, directory_named_index", [
    ("/app", False), ("/app/projects/demo", False), ("/app", True),
])
async def test_no_regular_index_returns_json_404(pages, url, directory_named_index):
    client, root = pages
    if directory_named_index:
        (root / "index.html").mkdir()
    response = await client.get(url)
    assert response.status_code == 404
    assert response.headers["content-type"].split(";")[0] == "application/json"
    assert response.json() == {"message": "前端文件未找到，请确保 frontend/ 目录存在"}


async def test_favicon_does_not_depend_on_the_index(pages):
    client, root = pages
    icon = (Path(__file__).resolve().parents[3] / "frontend" / "assets" / "arda-logo.ico").read_bytes()
    (root / "assets").mkdir()
    (root / "assets" / "arda-logo.ico").write_bytes(icon)
    response = await client.get("/favicon.ico")
    assert response.status_code == 200 and response.headers["content-type"] == "image/x-icon"
    assert response.content == icon
    assert "cache-control" not in response.headers
    assert "/favicon.ico" not in main.app.openapi()["paths"]


@pytest.mark.parametrize("asset", ["js/main.mjs", "js/dom/page-controls.mjs", "app.js"])
async def test_real_frontend_modules_have_a_javascript_media_type(pages, asset):
    client, _ = pages
    response = await client.get("/static/" + asset)
    assert response.status_code == 200
    assert response.headers["content-type"].split(";")[0] in {"text/javascript", "application/javascript"}


@pytest.mark.parametrize("path", ["/app", "/app/{path}"])
async def test_openapi_describes_html_success_and_json_error(path):
    responses = main.app.openapi()["paths"][path]["get"]["responses"]
    assert set(responses["200"]["content"]) == {"text/html"}
    assert set(responses["404"]["content"]) == {"application/json"}
