"""Use the real SQLite schema without touching any on-disk project."""
import pytest_asyncio

from database import Database, db


@pytest_asyncio.fixture
async def patched_db(monkeypatch):
    store = Database(":memory:")
    await store.connect()
    try:
        await store.init_tables()
        # Existing consumers bind the db object at import time.
        monkeypatch.setattr(db, "_db", store._db)
        monkeypatch.setattr(db, "_write_lock", store._write_lock)
        yield db
    finally:
        await store.disconnect()


@pytest_asyncio.fixture
async def seed_data(patched_db):
    """插入最小必要数据：project + requirement + parent ticket"""
    from utils import now_iso

    now = now_iso()

    await patched_db.execute(
        "INSERT INTO projects (id,name,description,status,tech_stack,config,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        ("proj-001", "TestProj", "", "active", "", "{}", now, now),
    )
    await patched_db.execute(
        "INSERT INTO requirements (id,project_id,title,description,priority,status,"
        "submitter,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        ("req-001", "proj-001", "Test Req", "", "medium", "in_progress", "tester", now, now),
    )
    await patched_db.execute(
        "INSERT INTO tickets (id,requirement_id,project_id,title,description,type,"
        "module,priority,sort_order,status,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        ("tk-parent", "req-001", "proj-001", "父任务", "描述", "feature",
         "core", 2, 0, "development_in_progress", now, now),
    )
    return {"project_id": "proj-001", "requirement_id": "req-001", "parent_ticket_id": "tk-parent"}
