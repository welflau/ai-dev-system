"""历史产物、磁盘截图和日志同时存在时，固定时间轴最终展示给用户的字段。"""
import json

import pytest
import pytest_asyncio

from api import tickets
from database import Database


@pytest_asyncio.fixture
async def media(tmp_path, monkeypatch):
    store = Database(":memory:")
    await store.connect()
    try:
        # 只建立本用例要读取的列，所有媒体文件来自临时仓库。
        for sql in ("CREATE TABLE artifacts(type,path,content,ticket_id,created_at)",
                    "CREATE TABLE tickets(id,project_id,requirement_id,result)",
                    "CREATE TABLE projects(id,git_repo_path,traits)",
                    "CREATE TABLE project_environments(project_id,env_type,status,url)"):
            await store.execute(sql)
        monkeypatch.setattr(tickets, "db", store)
        result = {"self_test": {"screenshots": [{"url": str(tmp_path / "images" / "dev.png")}]},
                  "screenshot_path": "checks/accept.png"}
        await store.execute("INSERT INTO tickets VALUES ('TK-1','P','REQ-2',?)", (json.dumps(result),))
        await store.execute("INSERT INTO projects VALUES ('P',?,'[]')", (str(tmp_path),))
        await store.execute("INSERT INTO project_environments VALUES ('P','dev','stopped','dev-url')")
        await store.execute("INSERT INTO project_environments VALUES ('P','test','running','test-url')")
        await store.execute("INSERT INTO artifacts VALUES ('asset_manifest',NULL,?,'TK-1',1)",
                            (json.dumps({"files": {"assets.yaml": "path: assets/hero.webp"}}),))
        await store.execute("INSERT INTO artifacts VALUES ('screenshot','ci/test.png',NULL,'TK-1',2)")
        docs = tmp_path / "docs/Reqs/2/1"
        (docs / "screenshots").mkdir(parents=True)
        for name in ("dev-notes.md", "code-review.md", "acceptance-review.md", "screenshots/h5_playtest.png"):
            (docs / name).touch()
        yield store
    finally:
        await store.disconnect()


@pytest.mark.asyncio
async def test_sources_are_merged_in_existing_order_with_separate_comment_rules(media):
    items = [
        {"_type": "comment", "phase": "assets_ready", "content": "`assets/hero.webp` `docs/a.pdf` `x/.ads-waiting-human.json`"},
        {"_type": "comment", "phase": "development_done"},
        {"action": "skill_step_done", "_detail": {"step_name": "H5 试玩", "preview_url": "override"}},
        {"agent_type": "ProductAgent", "action": "accept"},
        {"agent_type": "ReviewAgent", "action": "code_review"},
        {"agent_type": "TestAgent", "action": "complete", "to_status": "testing_done", "_detail": {"media_paths": ["top/a.png", "bare.png"]}},
        {"agent_type": "ArtistAgent", "action": "thought_start"},
        {"agent_type": "ArtistAgent", "action": "generate_assets"},
        {"action": "complete", "to_status": "clip_ready", "_report_files": ["old"], "_detail": {"outputs": [{"path": "docs/new"}]}},
    ]
    assert await tickets._annotate_media_previews("TK-1", items) is items
    assert items[0]["_media_paths"] == ["assets/hero.webp"]
    assert items[0]["_report_files"] == ["assets/hero.webp", "docs/a.pdf"]
    assert items[1]["_media_paths"] == ["images/dev.png"] and items[1]["_preview_url"] == "test-url"
    assert items[1]["_report_files"] == ["docs/Reqs/2/1/dev-notes.md"]
    assert items[2]["_media_paths"] == ["docs/Reqs/2/1/screenshots/h5_playtest.png"] and items[2]["_preview_url"] == "override"
    assert items[3]["_media_paths"] == ["checks/accept.png"] and items[3]["_report_files"] == ["docs/Reqs/2/1/acceptance-review.md"]
    assert items[4]["_report_files"] == ["docs/Reqs/2/1/code-review.md"]
    assert items[5]["_media_paths"] == ["top/a.png", "ci/test.png"] and items[5]["_preview_url"] == "test-url"
    assert "_media_paths" not in items[6] and items[7]["_media_paths"] == ["assets/hero.webp"]
    assert items[8]["_report_files"] == ["old", "docs/new"]


@pytest.mark.asyncio
async def test_legacy_video_has_no_web_preview_and_log_images_are_limited(media):
    await media.execute("UPDATE projects SET traits='pipeline:video，other'")
    files = [f"images/{i}.png" for i in range(15)]
    items = [{"agent_type": "DevAgent", "action": "complete", "to_status": "development_done", "_detail": {"files": files}}]
    await tickets._annotate_media_previews("TK-1", items)
    assert items[0]["_media_paths"] == files[:12] and "_preview_url" not in items[0]
