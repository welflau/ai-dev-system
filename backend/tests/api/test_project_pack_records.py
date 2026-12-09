"""项目套件只在相应项目下展示，重装沿用记录，移除记录不动已复制的文件。"""
import json
from unittest.mock import AsyncMock

import pytest

from api import projects
from database import Database
from events import event_manager
import pack_installer


@pytest.mark.asyncio
async def test_project_pack_reinstall_and_forget(tmp_path, monkeypatch):
    store = Database(":memory:")
    await store.connect()
    try:
        await store.init_tables()
        for pid in ("p", "q"):
            await store.insert("projects", {"id":pid, "name":pid, "git_repo_path":str(tmp_path),
                               "created_at":"2026-11-27", "updated_at":"2026-11-27"})
        monkeypatch.setattr(projects, "db", store)
        monkeypatch.setattr(event_manager, "publish_to_project", AsyncMock())
        monkeypatch.setattr(pack_installer, "_PACKS_DIR", tmp_path)
        monkeypatch.setattr(pack_installer, "list_packs", lambda: [{"name":"sample","display_name":"示例"}])
        def copy_files(*args, **kwargs):
            (tmp_path / "installed.txt").write_text("installed", encoding="utf8")
            return {"success":True,"installed_targets":["claude"],"copied_files":["installed.txt"]}
        monkeypatch.setattr(pack_installer, "install_pack", copy_files)
        assert (await projects.install_pack_for_project("p", "sample"))["success"]
        first, = (await projects.get_project_packs("p"))["packs"]
        assert first["display_name"] == "示例" and first["targets"] == ["claude"]
        assert (await projects.get_project_packs("q"))["packs"] == []
        assert (await projects.install_pack_for_project("p", "sample"))["success"]
        again, = (await projects.get_project_packs("p"))["packs"]
        assert first["id"] == again["id"]
        assert json.loads((await store.fetch_one("SELECT installed_packs FROM projects WHERE id='p'"))["installed_packs"]) == ["sample"]
        await projects.uninstall_pack_record("p", "sample")
        assert (tmp_path / "installed.txt").is_file()
        assert (await projects.get_project_packs("p"))["packs"] == []
        assert json.loads((await store.fetch_one("SELECT installed_packs FROM projects WHERE id='p'"))["installed_packs"]) == []
        audit = await store.fetch_all("SELECT project_id, action FROM ticket_logs ORDER BY rowid")
        assert {r["project_id"] for r in audit} == {"p"} and audit[-1]["action"] == "remove_pack"
    finally:
        await store.disconnect()
