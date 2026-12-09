"""技能目录只使用内存设置和临时 Markdown，不安装或运行技能。"""
import asyncio
import io
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import UploadFile

from api import skills as api
from database import Database
import skills


@pytest_asyncio.fixture
async def store(tmp_path, monkeypatch):
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        monkeypatch.setattr(api, "db", db)
        monkeypatch.setattr(api, "_CUSTOM_SKILLS_DIR", tmp_path)
        monkeypatch.setattr(skills, "skill_loader", SimpleNamespace(skills={}, get_all_skills_status=lambda: {}))
        for pid in ("p", "q"):
            await db.insert("projects", dict(id=pid, name=pid, created_at="1", updated_at="1"))
        yield db
    finally:
        await db.disconnect()


@pytest.mark.asyncio
async def test_upload_after_override_is_listed_and_removable_as_custom(store):
    await api.disable_project_skill("p", "custom.notes")
    await api.upload_custom_skill("p", UploadFile(filename="notes.md", file=io.BytesIO(b"# Design notes")))
    result = await api.list_project_skills("p")
    assert [(s["id"], s["source"], s["enabled"]) for s in result["skills"]] == [("custom.notes", "custom", True)]
    await api.reset_project_skill("p", "custom.notes")
    assert (await api.delete_custom_skill("p", "custom.notes"))["ok"]
    assert not (api._CUSTOM_SKILLS_DIR / "p" / "notes.md").exists()


@pytest.mark.asyncio
async def test_concurrent_overrides_keep_one_record_per_project(store):
    await asyncio.gather(*(api.disable_project_skill("p", "s") for _ in range(5)))
    await api.enable_project_skill("q", "s")
    assert await store.fetch_all("SELECT project_id,enabled FROM project_skills ORDER BY project_id") == [
        {"project_id": "p", "enabled": 0}, {"project_id": "q", "enabled": 1}]
