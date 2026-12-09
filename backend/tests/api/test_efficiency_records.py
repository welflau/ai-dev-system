"""只用内存数据库验证项目效率指标。"""
import pytest
import pytest_asyncio
from fastapi import HTTPException

from api import efficiency as api
from database import Database

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def store(monkeypatch):
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        monkeypatch.setattr(api, "db", db)
        for pid in ("p", "q"):
            await db.insert("projects", {"id": pid, "name": pid, "created_at": "2026-11-27", "updated_at": "2026-11-27"})
        yield db
    finally:
        await db.disconnect()


async def artifact(store, key, raw, pid="p"):
    await store.insert("artifacts", {"id": key, "project_id": pid, "content": raw, "type": "prd", "created_at": "2026-11-27"})


async def test_empty_and_missing_projects(store):
    await artifact(store, "other", '{"smart_probe_score":95}', pid="q")
    result = await api.get_efficiency("p")
    assert result == {"project_id": "p", "project_name": "p",
                      "delivery": {"completed_requirements": 0, "avg_delivery_days": None, "recent_requirements": []},
                      "smart_probe": {"avg_score": None, "sample_count": 0}, "agent_time": [],
                      "ticket_distribution": [], "rework": {"top_tickets": []}}
    with pytest.raises(HTTPException) as exc:
        await api.get_efficiency("missing")
    assert exc.value.status_code == 404


async def test_zero_is_a_measured_value(store):
    date = "2026-11-27"
    await store.insert("requirements", {"id": "r", "title": "Example", "project_id": "p", "description": "",
                       "status": "completed", "created_at": date, "updated_at": date, "completed_at": date})
    await artifact(store, "zero", '{"smart_probe_score":0}')
    result = await api.get_efficiency("p")
    assert result["smart_probe"] == {"avg_score": 0, "sample_count": 1}
    assert result["delivery"]["avg_delivery_days"] == 0 and result["delivery"]["completed_requirements"] == 1


async def test_invalid_samples_do_not_break_valid_scores_or_delivery(store):
    for i, raw in enumerate(['[]', 'bad', '{"smart_probe_score":[]}', '{"smart_probe_score":true}',
                             '{"smart_probe_score":"bad"}', '{"smart_probe_score":1e309}', '{"smart_probe_score":9.5}']):
        await artifact(store, str(i), raw)
    await store.insert("requirements", {"id": "legacy", "title": "Legacy", "project_id": "p", "description": "",
                       "status": "completed", "created_at": "unknown", "updated_at": "today", "completed_at": "unknown"})
    result = await api.get_efficiency("p")
    assert result["smart_probe"] == {"avg_score": 9.5, "sample_count": 1}
    assert result["delivery"]["avg_delivery_days"] is None and result["delivery"]["completed_requirements"] == 1
