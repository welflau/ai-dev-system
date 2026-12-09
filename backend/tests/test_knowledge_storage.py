"""文档文件与 FTS 索引共享路径和归属，替换失败不能丢失已有索引。"""
import pytest
import pytest_asyncio
from fastapi import HTTPException

from api import knowledge as api
from database import Database
import knowledge_documents
from materials import registry as materials
from repositories import knowledge


@pytest_asyncio.fixture
async def store(tmp_path, monkeypatch):
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        for mod in (knowledge_documents, api):
            monkeypatch.setattr(mod, "GLOBAL_DOCS_DIR", tmp_path / "global")
            monkeypatch.setattr(mod, "PROJECTS_DIR", tmp_path / "projects")
        monkeypatch.setattr(materials, "db", db)
        monkeypatch.setattr(api, "db", db)
        yield db
    finally:
        await db.disconnect()


@pytest.mark.asyncio
async def test_promoted_material_and_http_share_document_and_index(store, tmp_path):
    src = tmp_path / "memo.txt"
    src.write_text("第一版", encoding="utf-8")
    saved = await materials.MaterialRegistry()._promote_knowledge({"name": "PRD.txt", "project_id": "studio"}, src)
    assert saved == "PRD.md"
    assert (api._get_docs_dir("studio") / saved).read_text(encoding="utf-8") == "第一版"
    await api._upsert_knowledge_index("studio", saved, "project replacement")
    await api._upsert_knowledge_index(None, saved, "global copy")
    await api._upsert_knowledge_index(None, saved, "global replacement")
    rows = await store.fetch_all("SELECT project_id, content, agent_scope FROM knowledge_index ORDER BY project_id")
    assert rows == [
        {"project_id": None, "content": "global replacement", "agent_scope": "planner"},
        {"project_id": "studio", "content": "project replacement", "agent_scope": "planner"},
    ]
    await api._delete_knowledge_index("studio", saved)
    assert await store.fetch_all("SELECT content FROM knowledge_fts WHERE knowledge_fts MATCH 'replacement'") == [
        {"content": "global replacement"},
    ]


@pytest.mark.asyncio
async def test_failed_index_replacement_preserves_searchable_document(store):
    await knowledge.upsert_document(store, None, "guide.md", "original text")
    await store.execute("""CREATE TRIGGER reject_new_content BEFORE INSERT ON knowledge_index
                           WHEN NEW.content='rejected' BEGIN SELECT RAISE(ABORT, 'cannot index'); END""")
    await knowledge.upsert_document(store, None, "guide.md", "rejected")
    assert await store.fetch_all("SELECT content FROM knowledge_fts WHERE knowledge_fts MATCH 'original'") == [
        {"content": "original text"},
    ]
    await api._upsert_tickets_fts("t", "studio", "obsolete text")
    await api._upsert_tickets_fts("t", "studio", "replacement text")
    assert await store.fetch_all("SELECT search_text FROM tickets_fts WHERE ticket_id='t'") == [
        {"search_text": "replacement text"},
    ]


@pytest.mark.asyncio
async def test_catalog_browse_and_search_share_paging_and_scope(store):
    for project, name in ((None, "sys_docs__guide.md"), (None, "notes.md"), ("p", "notes.md"), ("q", "other.md")):
        await knowledge.upsert_document(store, project, name, "catalog sample")
    await store.execute("UPDATE knowledge_index SET used_count=2 WHERE project_id='p'")
    result = await api.list_knowledge_index(q="catalog", sort="hits", limit=1)
    assert (result["total_filtered"], result["items"][0]["project_id"], result["stats"]["total_hits"]) == (4, "p", 2)
    assert "**catalog**" in result["items"][0]["snippet"]
    page = await api.list_knowledge_index(scope="project", project_id="p", offset=1)
    assert not page["items"] and page["total_filtered"] == 1
    assert (await api.list_system_docs())["docs"][0]["display_name"] == "guide.md"
    found = await api.lookup_knowledge_index("docs/notes", "p")
    assert found["project_id"] == "p" and found["display_name"] == "notes"
    assert (await api.get_knowledge_index_doc(found["id"]))["content"] == "catalog sample"
    assert (await api.search_knowledge_get("catalog", "p"))["count"] == 3
    for error, status in ((api.list_knowledge_index(scope="bad"), 400), (api.lookup_knowledge_index("absent", "p"), 404)):
        with pytest.raises(HTTPException) as err:
            await error
        assert err.value.status_code == status


@pytest.mark.asyncio
async def test_empty_catalog_counts_are_zero(store):
    result = await api.list_knowledge_index()
    assert set(result["stats"].values()) == {0}


@pytest.mark.asyncio
async def test_project_document_with_reserved_prefix_stays_in_project(store):
    await knowledge.upsert_document(store, "p", "sys_docs__owned.md", "project only")
    result = await api.list_knowledge_index(scope="system")
    assert result["stats"]["project_count"] == 1 and result["stats"]["system_count"] == 0
    assert not result["items"]
    row, = (await api.list_knowledge_index(q="project", scope="project", project_id="p"))["items"]
    assert row["scope"] == "project" and row["display_name"] == row["filename"]
    assert (await api.get_knowledge_index_doc(row["id"]))["scope"] == "project"


@pytest.mark.asyncio
async def test_doc_suffix_lookup_treats_underscores_literally(store):
    await knowledge.upsert_document(store, "p", "docs__noteXone.md", "different")
    with pytest.raises(HTTPException) as err:
        await api.lookup_knowledge_index("note_one", "p")
    assert err.value.status_code == 404
    await knowledge.upsert_document(store, "p", "docs__note_one.md", "right")
    assert (await api.lookup_knowledge_index("note_one", "p"))["filename"] == "docs__note_one.md"


async def _studio(store, location):
    await store.insert("projects", {"id": "p", "name": "studio", "git_repo_path": location,
                                    "created_at": "2026-11-27", "updated_at": "2026-11-27"})


@pytest.mark.asyncio
async def test_sync_preview_matches_saved_files_and_fts(store, tmp_path):
    root = tmp_path / "repo"
    docs = root / "docs"
    docs.mkdir(parents=True)
    (docs / "note.md").write_text("shared catalog", encoding="utf8")
    (docs / "large.md").write_bytes(b"x" * 500_001)
    await _studio(store, str(root))
    await api.update_scan_paths("p", api.ScanPathsBody(scan_paths=[{"path": "docs"}]))
    preview = await api.preview_sync("p")
    saved = await api.sync_from_repo("p")
    assert (preview["sync_count"], preview["skipped_count"], saved["total"]) == (1, 1, 2)
    assert saved["synced"][0]["saved_as"] == "docs__note.md"
    assert (api._get_docs_dir("p") / "docs__note.md").read_text(encoding="utf8") == "shared catalog"
    assert (await api.search_knowledge_get("catalog", "p"))["count"] == 1


@pytest.mark.asyncio
async def test_empty_repository_setting_never_uses_server_cwd(store, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "docs").mkdir()
    await _studio(store, "")
    for fn in (api.preview_sync, api.sync_from_repo):
        with pytest.raises(HTTPException) as exc:
            await fn("p")
        assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_disabled_and_overlapping_paths(store, tmp_path):
    root = tmp_path / "repo"
    docs = root / "docs"
    (docs / "guide").mkdir(parents=True)
    (docs / "guide" / "note.md").write_text("notes", encoding="utf8")
    await _studio(store, str(root))
    await api.update_scan_paths("p", api.ScanPathsBody(scan_paths=[{"path": "docs", "enabled": False}]))
    assert (await api.preview_sync("p"))["total"] == 0
    await api.update_scan_paths("p", api.ScanPathsBody(scan_paths=[{"path": "docs"}, {"path": "docs/guide"}]))
    assert (await api.sync_from_repo("p"))["total"] == 1
