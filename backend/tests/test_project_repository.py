"""项目读接口保留历史数据库格式，并区分缺失项目和未设置仓库路径。"""
import json

import pytest
import pytest_asyncio

from database import Database
from repositories import projects


@pytest_asyncio.fixture
async def store():
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        await db.insert("projects", {
            "id": "p", "name": "工作室", "created_at": "2026-11-27",
            "updated_at": "2026-11-27", "traits": '["video"]',
        })
        yield db
    finally:
        await db.disconnect()


@pytest.mark.asyncio
async def test_full_row_identity_and_absent_project(store):
    row = await projects.get_project(store, "p")
    assert row["name"] == "工作室" and row["traits"] == '["video"]'
    assert await projects.get_identity(store, "p") == {"id": "p"}
    assert await projects.project_exists(store, "p") is True
    assert await projects.get_project(store, "absent") is None
    assert await projects.project_exists(store, "absent") is False


@pytest.mark.asyncio
async def test_repo_path_distinguishes_absence_null_and_configured_path(store):
    assert await projects.find_repo_location(store, "absent") is None
    assert await projects.find_repo_location(store, "p") == {"git_repo_path": None}
    assert await projects.get_repo_path(store, "absent", missing="") == ""
    assert await projects.get_repo_path(store, "p", missing="") is None
    await store.update("projects", {"git_repo_path": "work/studio"}, "id=?", ("p",))
    assert await projects.get_repo_path(store, "p") == "work/studio"


@pytest.mark.asyncio
async def test_decode_traits_and_preserve_caller_error_handling(store):
    assert await projects.get_traits(store, "p") == ["video"]
    assert await projects.get_traits(store, "absent") == []
    for raw in (None, "", "{}", '"video"'):
        await store.update("projects", {"traits": raw}, "id=?", ("p",))
        assert await projects.get_traits(store, "p") == []
    await store.update("projects", {"traits": "["}, "id=?", ("p",))
    with pytest.raises(json.JSONDecodeError):
        await projects.get_traits(store, "p")
