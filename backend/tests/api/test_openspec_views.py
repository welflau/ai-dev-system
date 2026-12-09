"""按项目读取工单规格，只统计仍计入项目的工单。"""
import pytest
import pytest_asyncio

from api import openspec
from capability_check import _short_ticket_id
from database import Database


@pytest_asyncio.fixture
async def store(tmp_path, monkeypatch):
    store = Database(":memory:")
    await store.connect()
    try:
        await store.init_tables()
        monkeypatch.setattr(openspec, "db", store)
        for pid in ("p", "q"):
            dates = dict(created_at="now", updated_at="now")
            await store.insert("projects", dict(id=pid, name=pid, git_repo_path=str(tmp_path / pid), **dates))
            await store.insert("requirements", dict(id=pid, project_id=pid, title=pid, description="", **dates))
            await store.insert("tickets", dict(id=pid, project_id=pid, requirement_id=pid, title=pid, **dates))
        yield store
    finally:
        await store.disconnect()


@pytest.mark.asyncio
async def test_versions_prefer_persisted_content_and_include_disk_only_versions(store, tmp_path):
    await store.insert("ticket_spec_versions", dict(id="v", ticket_id="p", version=2, content="DB", created_at="when"))
    path = tmp_path / "p" / "openspec" / "changes" / _short_ticket_id("p")
    path.mkdir(parents=True)
    (path / "specs.v1.md").write_text("old", encoding="utf8")
    (path / "specs.v2.md").write_text("disk", encoding="utf8")
    result = await openspec.get_ticket_spec_versions("p", "p")
    assert [(x["version"], x["content"]) for x in result["versions"]] == [(1, "old"), (2, "DB")]


@pytest.mark.asyncio
async def test_foreign_ticket_does_not_use_version_rows_or_stale_directory(store, tmp_path):
    await store.insert("ticket_spec_versions", dict(id="v", ticket_id="q", version=1, content="other", created_at="when"))
    path = tmp_path / "p" / "openspec" / "changes" / _short_ticket_id("q")
    path.mkdir(parents=True)
    (path / "specs.v1.md").write_text("leftover", encoding="utf8")
    assert (await openspec.get_ticket_spec_versions("p", "q"))["versions"] == []
    assert (await openspec.get_ticket_openspec("p", "q"))["initialized"] is False


@pytest.mark.asyncio
async def test_archive_belongs_to_exact_ticket_even_without_working_copy(store, tmp_path):
    await store.update("tickets", {"openspec_stage":"archived"}, "id=?", ("p",))
    archive = tmp_path / "p/openspec/changes/archive"
    for name in ("2026-11-27-c-p", "2026-11-27-c-p-other", "2026-11-27-c-q"):
        (archive / name / "specs/feature").mkdir(parents=True)
        (archive / name / "specs/feature/spec.md").write_text(name, encoding="utf8")
    view = await openspec.get_ticket_openspec("p","p")
    assert view["openspec_stage"] == "archived" and view["location"] == "missing" and not view["files"]
    assert [v["path"] for v in view["archives"]] == ["openspec/changes/archive/2026-11-27-c-p"]
    assert view["archives"][0]["files"]["specs_feature_spec"]["content"] == "2026-11-27-c-p"
    assert not (await openspec.get_ticket_openspec("p","q"))["archives"]


@pytest.mark.asyncio
async def test_missing_repo_keeps_ticket_evidence_and_board_uses_latest_own_event(store):
    from repositories.tickets import board_rows
    await store.update("tickets", {"openspec_stage":"proposed"}, "id=?", ("p",))
    await store.update("projects", {"git_repo_path":""}, "id=?", ("p",))
    for i, action in enumerate(("openspec_propose_started", "openspec_propose_partial")):
        await store.insert("ticket_logs",dict(id=str(i),project_id="p",ticket_id="p",action=action,created_at=str(i)))
    view = await openspec.get_ticket_openspec("p","p")
    assert view["openspec_stage"] == "proposed" and view["location"] == "repo_unavailable"
    assert (await board_rows(store, "p", "p"))[0]["openspec_action"] == "openspec_propose_partial"


@pytest.mark.asyncio
async def test_coverage_numerators_use_same_tickets_as_total(store):
    await store.update("tickets", {"openspec_stage": "verified", "change_count": 1, "status": "done"}, "id=?", ("p",))
    for tid in ("stopped1", "stopped2"):
        await store.insert("tickets", dict(id=tid, project_id="p", requirement_id="p", title=tid, status="cancelled",
                           change_count=1, created_at="now", updated_at="now"))
    for tid in ("p", "stopped1", "stopped2"):
        await store.insert("ticket_logs", dict(id=tid, ticket_id=tid, project_id="p", action="superpowers_skill", created_at="now"))
    result = await openspec.get_project_openspec_stats("p")
    assert result == {"total": 1, "openspec": {"proposed": 0, "verified": 1, "archived": 0, "coverage_pct": 100},
                      "superpowers": {"activated": 1, "coverage_pct": 100},
                      "harness": {"done": 1, "changed": 1, "done_pct": 100}}
