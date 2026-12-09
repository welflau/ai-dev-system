import json
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from api import projects
from database import Database
from models import ProjectUpdate
from repositories import projects as repo


@pytest_asyncio.fixture
async def store(monkeypatch):
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        await db.insert("projects",dict(id="p",name="项目",created_at="now",updated_at="now"))
        monkeypatch.setattr(projects,"db",db)
        yield db
    finally:
        await db.disconnect()


@pytest.mark.asyncio
async def test_slow_git_sync_does_not_overwrite_later_remote_edit(store, monkeypatch):
    monkeypatch.setattr(projects.git_manager,"repo_exists",lambda pid:True)
    async def concurrent(pid,url):
        await repo.change_remote(store,pid,"mirror","fixture-mirror")
        await repo.change_remote(store,pid,"origin","newer-url")
    monkeypatch.setattr(projects.git_manager,"set_remote",concurrent)
    monkeypatch.setattr(projects,"get_project",lambda pid:repo.get_project(store,pid))
    out = await projects.update_project("p",ProjectUpdate(name="新名字",git_remote_url="older-url"))
    assert out["name"] == "新名字" and out["git_remote_url"] == "newer-url"
    assert dict((r["name"],r["url"]) for r in json.loads(out["git_remotes"])) == {"origin":"newer-url","mirror":"fixture-mirror"}


@pytest.mark.asyncio
async def test_traits_confidence_preserved_and_non_object_history_repaired(store, monkeypatch):
    monkeypatch.setattr(projects,"_load_valid_traits",lambda:{"engine:ue5","platform:web"})
    await store.execute("UPDATE projects SET traits_confidence=?", (json.dumps({"engine:ue5":{"source":"scan"}}),))
    result = await projects.update_project_traits("p",projects.UpdateTraitsRequest(traits=["engine:ue5","extra:x","engine:ue5"]))
    assert result["traits"] == ["engine:ue5","extra:x"] and result["unknowns"] == ["extra:x"]
    assert result["traits_confidence"]["engine:ue5"] == {"source":"scan"}
    assert result["traits_confidence"]["extra:x"]["source"] == "manual_edit"
    await store.execute("UPDATE projects SET traits_confidence='[]',traits='[null, 9]'")
    assert (await projects.get_project_traits("p"))["traits_confidence"] == {}
    assert not (await projects.get_project_ue_config("p"))["is_ue_project"]
    assert (await projects.update_project_ue_config("p",projects.UEConfigRequest(ue_target_config="Shipping")))["message"] == "UE 配置已更新"
    assert (await projects.get_project_ue_config("p"))["ue_target_config"] == "Shipping"
