"""离线验证后台与 MCP 共用的导入结果；只在临时目录读写。"""
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

import config
import database
import runtime_facade
from engines.ue_assets import import_asset


@pytest_asyncio.fixture
async def library(tmp_path, monkeypatch):
    root = tmp_path / "library"
    root.mkdir()
    store = database.Database(str(tmp_path / "assets.sqlite"))
    await store.connect()
    monkeypatch.setattr(database, "db", store)
    monkeypatch.setattr(config.settings, "ART_ASSETS_LOCAL_PATH", str(root))
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    try:
        await store.execute("CREATE TABLE art_assets (id TEXT, file_path TEXT, ue_path TEXT, last_used_at TEXT)")
        yield root, store
    finally:
        await store.disconnect()


@pytest.mark.asyncio
async def test_mcp_and_workers_share_verified_import(library, monkeypatch):
    import ue_mcp_server

    root, store = library
    (root / "tile.png").touch()
    await store.insert("art_assets", {"id": "IMG-123", "file_path": "tile.png"})
    editor = AsyncMock(return_value={"success": True, "stdout": "IMPORT_OK=True"})
    monkeypatch.setattr(ue_mcp_server, "_ue_run", editor)
    result = await ue_mcp_server._ue_import_asset_impl("IMG-123", "p1", timeout=3)
    assert result["ue_path"] == "/Game/Textures/AI/T_123"
    assert result["local_path"] == (root / "tile.png").resolve().as_posix()
    assert editor.await_args.kwargs == {"project_id": "p1", "timeout": 3}
    row = await store.fetch_one("SELECT * FROM art_assets WHERE id='IMG-123'")
    assert row["ue_path"] == result["ue_path"] and row["last_used_at"]


@pytest.mark.asyncio
async def test_rejected_files_do_not_reach_editor(library):
    root, store = library
    outside = root.parent / "other.png"
    outside.touch()
    editor = AsyncMock()
    for name, path in (("outside", str(outside)), ("missing", "missing.png")):
        await store.insert("art_assets", {"id": name, "file_path": path})
        assert not (await import_asset(name, "p1", run_editor=editor))["success"]
    editor.assert_not_awaited()
    assert await store.fetch_all("SELECT id FROM art_assets WHERE last_used_at IS NOT NULL") == []


def test_model_accessors_honor_registered_clients(monkeypatch):
    default = object()
    monkeypatch.setitem(runtime_facade._handlers, "model.default", default)
    monkeypatch.setitem(runtime_facade._handlers, "model.client_factory", object)
    assert runtime_facade.default_model_client() is default
    assert runtime_facade.new_model_client() is not runtime_facade.new_model_client()
