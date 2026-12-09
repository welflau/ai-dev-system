"""项目换仓库后封面立即跟随；命中磁盘或缓存时不再扫描历史工单数据。"""
from unittest.mock import AsyncMock

import pytest

from api import projects
from database import Database
import config


@pytest.mark.asyncio
async def test_cover_follows_changed_workspace_without_history_reads(tmp_path, monkeypatch):
    store = AsyncMock()
    store.fetch_all.return_value = []
    monkeypatch.setattr(projects, "db", store)
    monkeypatch.setattr(projects, "_PROJECT_PREVIEW_CACHE", {})
    monkeypatch.setattr(projects, "_ensure_git_path", lambda _: None)
    for repo, name in (("first", "cover-old.png"), ("second", "cover-new.png")):
        root = tmp_path / repo
        path = root / "public/brand" / name
        path.parent.mkdir(parents=True)
        path.write_bytes(bytes(1600))
        items = [{"id": "p", "git_repo_path": str(root)}]
        first = await projects._attach_project_preview_images(items)
        assert first[0]["preview_image"].endswith("/" + name)
        assert await projects._attach_project_preview_images(items) == first
        assert "preview_image" not in items[0]
    store.fetch_all.assert_not_awaited()

@pytest.mark.asyncio
async def test_history_is_per_project_and_ticket_wins_over_log(tmp_path, monkeypatch):
    store = Database(":memory:")
    await store.connect()
    try:
        await store.init_tables()
        monkeypatch.setattr(projects, "db", store)
        monkeypatch.setattr(projects, "_PROJECT_PREVIEW_CACHE", {})
        monkeypatch.setattr(projects, "_ensure_git_path", lambda _: None)
        monkeypatch.setattr(config, "BASE_DIR", tmp_path)
        items = []
        for pid in ("p", "q", "noisy"):
            dated = dict(created_at="then", updated_at="then")
            await store.insert("projects", dict(id=pid, name=pid, **dated))
            await store.insert("requirements", dict(id=pid, project_id=pid, title=pid, description="", **dated))
            await store.insert("tickets", dict(id=pid, project_id=pid, requirement_id=pid, title=pid,
                               result="docs/screenshots/result.png" if pid == "q" else "", **dated))
            if pid != "noisy":
                items.append({"id": pid, "git_repo_path": str(tmp_path / pid)})
        async with store.transaction() as conn:
            await conn.executemany(
                "INSERT INTO ticket_logs(id, project_id, ticket_id, action, detail, created_at) VALUES(?,?,?,'complete',?,?)",
                [(str(i), pid, pid, f"docs/screenshots/{pid}.png", f"{i:03}") for i, pid in
                 enumerate(["p", "q"] + ["noisy"] * 401)],
            )
        result = await projects._attach_project_preview_images(items)
        assert [p["preview_image"] for p in result] == [
            "/api/projects/p/git/file-raw?path=docs/screenshots/p.png",
            "/api/projects/q/git/file-raw?path=docs/screenshots/result.png",
        ]
    finally:
        await store.disconnect()
