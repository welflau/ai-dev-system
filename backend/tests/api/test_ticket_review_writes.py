import asyncio
import json
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import BackgroundTasks, HTTPException

from api import tickets as api
from database import Database
from git_manager import safe_revert_path, _revert_target


@pytest_asyncio.fixture
async def store(monkeypatch):
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        for pid in ("p","q"):
            await db.insert("projects",dict(id=pid,name=pid,created_at="now",updated_at="now"))
            await db.insert("requirements",dict(id=pid,project_id=pid,title=pid,description=pid,created_at="now",updated_at="now"))
            await db.insert("tickets",dict(id=pid,requirement_id=pid,project_id=pid,title=pid,created_at="now",updated_at="now"))
        monkeypatch.setattr(api,"db",db)
        monkeypatch.setattr(api.event_manager,"publish_to_project",AsyncMock())
        yield db
    finally:
        await db.disconnect()


@pytest.mark.asyncio
async def test_reply_target_and_repeat_delete(store):
    tasks = BackgroundTasks()
    parent = await api.add_ticket_comment("q",{"content":"其他项目"},tasks)
    with pytest.raises(HTTPException) as err:
        await api.add_ticket_comment("p",{"content":"引用","reply_to_comment_id":parent["id"]},tasks)
    assert err.value.status_code == 400 and len(tasks.tasks)==1
    local = await api.add_ticket_comment("q",{"content":"答复","reply_to_comment_id":parent["id"]},tasks)
    deleted = await asyncio.gather(*(api.delete_ticket_comment("q",local["id"]) for _ in range(2)),return_exceptions=True)
    assert sum(isinstance(r, HTTPException) and r.status_code==404 for r in deleted)==1
    assert api.event_manager.publish_to_project.await_count == 2


@pytest.mark.asyncio
async def test_revert_preview_accepts_only_this_tickets_relative_files(store):
    for i,(pid,path,meta) in enumerate([
        ("p","src/a.py", {"git":{"files":["src/b.py","../outside"]}}),
        ("q","foreign",{}),("p","/absolute",[]),("p",".git/config",{"git":{"files":"string"}})]):
        await store.insert("artifacts",dict(id=str(i),project_id=pid,ticket_id="p",type="file",path=path,
                           metadata=json.dumps(meta),created_at="now"))
    plan = await api._build_ticket_revert_plan("p","p")
    assert plan["files"] == ["src/a.py","src/b.py"]


def test_revert_target_rejects_roots_and_metadata_without_touching_disk(tmp_path):
    for raw in [".","./","/","C:/Windows","../parent","sub/.git/config","src/*",":(glob)*"]:
        assert safe_revert_path(raw) is None
    assert _revert_target(tmp_path,".") is None
    assert _revert_target(tmp_path,"src/doc.txt")==tmp_path/"src"/"doc.txt"
