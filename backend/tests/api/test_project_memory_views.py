"""项目记忆查看/删除：仅可访问当前项目与可见的全局记录。"""
from unittest.mock import Mock

import pytest
import pytest_asyncio
from fastapi import HTTPException

import cli_file_memory
import database
from api import projects


@pytest_asyncio.fixture
async def env(monkeypatch,tmp_path):
    db=database.Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        await db.insert("projects",dict(id="p",name="p",git_repo_path=str(tmp_path),created_at="now",updated_at="now"))
        for mid,pid,title,kind,date in (("own","p","Same","note","2026-01-02"),("global","__global__","shared","decision","2026-01-01"),
                                       ("foreign","q","private","note","2026-01-04")):
            await db.insert("agent_memory",dict(id=mid,project_id=pid,type=kind,title=title,content="text",created_at=date))
        monkeypatch.setattr(database,"db",db)
        monkeypatch.setattr(projects,"db",db)
        files=Mock(return_value=[dict(id="cli:1",title="same",created_at="2030"),dict(id="cli:2",title="file",created_at="2026-01-03")])
        monkeypatch.setattr(cli_file_memory,"load_cli_file_memories",files)
        yield db,files
    finally:
        await db.disconnect()


@pytest.mark.asyncio
async def test_project_cannot_delete_unrelated_memory(env):
    db,files=env
    await projects.delete_memory("p","foreign")
    assert await db.fetch_one("SELECT id FROM agent_memory WHERE id='foreign'") == {"id":"foreign"}
    with pytest.raises(HTTPException) as error:
        await projects.delete_memory("p","cli:2")
    assert error.value.status_code==400
    await projects.delete_memory("p","own")
    assert not await db.fetch_one("SELECT id FROM agent_memory WHERE id='own'")


@pytest.mark.asyncio
async def test_file_and_db_records_keep_project_scope_dedup_and_limit(env):
    _,files=env
    data=await projects.list_memory("p",limit=2)
    assert [m["id"] for m in data["memories"]]==["cli:2","own"]
    assert data["total"]==2 and data["memories"][1]["source"]=="ads"
    files.reset_mock()
    data=await projects.list_memory("__global__",type="decision")
    assert [m["id"] for m in data["memories"]]==["global"]
    files.assert_not_called()
