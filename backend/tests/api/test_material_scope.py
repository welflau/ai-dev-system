import asyncio
import sqlite3

import pytest
import pytest_asyncio
from fastapi import HTTPException

from api import session_materials as api
from database import Database
from materials import registry


@pytest_asyncio.fixture
async def store(tmp_path, monkeypatch):
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        monkeypatch.setattr(api, "db", db)
        monkeypatch.setattr(registry, "db", db)
        monkeypatch.setattr(registry, "BASE_DIR", tmp_path)
        monkeypatch.setattr(registry, "MATERIALS_ROOT", tmp_path / "materials")
        for pid in ("p","q"):
            await db.insert("projects", dict(id=pid,name=pid,created_at="now",updated_at="now"))
            await db.insert("requirements",dict(id=pid,project_id=pid,title="任务",description="",created_at="now",updated_at="now"))
            await db.insert("tickets",dict(id=pid,requirement_id=pid,project_id=pid,title="任务",created_at="now",updated_at="now"))
        for sid, pid in (("global",None),("default","q"),("one","p")):
            await db.insert("chat_sessions",dict(id=sid,project_id=pid,title=sid,created_at="now",updated_at="now"))
        yield db
    finally:
        await db.disconnect()


@pytest.mark.asyncio
async def test_shared_legacy_session_reads_only_its_own_messages_and_materials(store):
    for pid in ("p","q","__global__"):
        await store.insert("chat_messages",dict(id=pid,project_id=pid,session_id="default",role="user",
                           content="【附件：记录.txt】\n"+pid,created_at="now"))
    for pid in ("p","q",None):
        result = await api._list_materials("default", pid)
        item, = result["materials"]
        assert item["project_id"] == pid and item["name"] == "记录.txt"
        assert registry.material_registry.resolve_file(item).read_text(encoding="utf8") == (pid or "__global__")
    for pid, sid in [(None,"one"), ("p","global"), ("q","one")]:
        with pytest.raises(HTTPException) as ex:
            await api._list_materials(sid, pid)
        assert ex.value.status_code == 404


@pytest.mark.asyncio
async def test_pin_and_promote_check_owner_despite_same_session_id(store):
    reg = registry.material_registry
    other = await reg.attach(session_id="one", project_id="q", name="q", content=b"q")
    with pytest.raises(HTTPException):
        await api.pin_project_material("p","one",other["id"],api.PinBody())
    mine = await reg.attach(session_id="one", project_id="p", name="p", content=b"p")
    with pytest.raises(HTTPException) as ex:
        await api.promote_project_material("p","one",mine["id"],api.PromoteBody(sink="ticket",ticket_id="q"))
    assert ex.value.status_code == 404
    await store.execute("CREATE TRIGGER deny BEFORE UPDATE ON session_materials BEGIN SELECT RAISE(ABORT,'deny'); END")
    with pytest.raises(sqlite3.IntegrityError):
        await reg.promote(mine["id"], "ticket", ticket_id="p")
    assert not (await store.fetch_one("SELECT description FROM tickets WHERE id='p'"))["description"]
    await store.execute("DROP TRIGGER deny")
    await asyncio.gather(*(reg.promote(mine["id"], "ticket", ticket_id="p") for _ in range(2)))
    assert (await store.fetch_one("SELECT description FROM tickets WHERE id='p'"))["description"].count("[p]") == 1


@pytest.mark.asyncio
async def test_url_scope_and_scratch_cap_follow_owner(store, monkeypatch):
    reg = registry.material_registry
    root = registry.BASE_DIR / "chat_images"
    root.mkdir()
    (root / "example.png").write_bytes(b"fixture")
    (registry.BASE_DIR / "unrelated.txt").write_bytes(b"fixture")
    assert not await reg.attach_urls(session_id="one",project_id="p",origin="upload",urls=["/chat-images/../unrelated.txt"])
    monkeypatch.setattr(registry,"KEEP_SCRATCH",1)
    for pid in ("p","q"):
        rows = await reg.attach_urls(session_id="default",project_id=pid,origin="upload",urls=["/chat-images/example.png"])
        assert len(rows) == 1 and rows[0]["project_id"] == pid
    assert len(await store.fetch_all("SELECT id FROM session_materials")) == 2
    with pytest.raises(ValueError, match="会话 ID"):
        await reg.attach(session_id="../other", project_id="p", name="sample", content=b"fixture")
