"""甘特图同时接受带偏移和旧时间，确保每项需求都有显示位置。"""
from datetime import datetime
from unittest.mock import AsyncMock

import pytest

from api import roadmap


@pytest.mark.asyncio
@pytest.mark.parametrize("orphan", [False, True])
async def test_mixed_time_and_unlinked_requirement_remain_visible(monkeypatch, orphan):
    store = AsyncMock()
    store.fetch_one.return_value = {"id": "p"}
    start = "2026-04-01T09:00:00+08:00" if not orphan else "2026-04-01T09:00:00"
    milestones = [] if orphan else [dict(id="m", title="计划", status="planned", planned_end="2026-04-03T00:00:00Z")]
    store.fetch_all.side_effect = [milestones, [dict(id="r", title="需求", status="completed", created_at=start, milestone_id="m")],
                                   [dict(id="t", title="工单", requirement_id="r", status="deployed", created_at=start,
                                         updated_at="2026-04-02T00:00:00")]]
    monkeypatch.setattr(roadmap, "db", store)
    monkeypatch.setattr(roadmap, "wall_now", lambda: datetime(2026, 4, 7))
    result = await roadmap.get_roadmap("p")
    if orphan:
        rows = result["unassigned_requirements"]
    else:
        ms, = result["milestones"]
        assert ms["progress"] == 100 and not ms["is_delayed"]
        rows = ms["requirements"]
    req, = rows
    assert req["id"] == "r" and req["tickets"][0]["id"] == "t"
    assert req["start"] == start and req["end"] == "2026-04-02T00:00:00"
    assert result["summary"]["done_tickets"] == result["summary"]["total_requirements"] == 1
