"""用 ASGI 的真实路由匹配验证资产目录，不调用网络搜索或编辑器。"""
import httpx
import pytest
from fastapi import FastAPI

from api import art_assets
from database import Database


@pytest.mark.asyncio
async def test_catalog_filters_paths_counts_and_ue_collection(monkeypatch):
    store = Database(":memory:")
    await store.connect()
    try:
        await store.init_tables()
        monkeypatch.setattr(art_assets, "db", store)
        for key, tags, used, ue in (("a", '["blue"]', 2, "/Game/UI/A"), ("b", "invalid", 3, "/Plugin/B"),
                                     ("c", "[]", 0, "")):
            await store.insert("art_assets", dict(id=key,name="item-"+key,type="icon",tags=tags,source="manual",
                               format="svg", used_count=used, added_at="2026-11-27", ue_path=ue))
        app = FastAPI()
        app.include_router(art_assets.router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/api/art-assets/",
                                     follow_redirects=True) as client:
            page = (await client.get("",params={"type":"icon","format":"svg","limit":1})).json()
            assert page["total"] == 3 and page["assets"][0]["tags"] == [] and page["assets"][0]["id"] == "b"
            blue = (await client.get("",params={"q":"blue"})).json()
            assert [r["id"] for r in blue["assets"]] == ["a"]
            await client.post("a/use")
            assert (await client.get("a")).json()["used_count"] == 3
            assert (await client.get("stats")).json()["by_source"] == [{"source":"manual","cnt":3}]
            assert (await client.patch("missing/ue-path", json={"ue_path":""})).status_code == 404
            result = await client.get("ue-imported")
            assert result.status_code == 200
            assert [r["id"] for r in result.json()["assets"]] == ["a"]
            assert (await client.patch("a/ue-path", json={})).json()["ue_path"] == ""
            assert (await client.get("ue-imported")).json() == {"assets":[],"total":0}
    finally:
        await store.disconnect()
