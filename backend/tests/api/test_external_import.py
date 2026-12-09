import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio
from fastapi import HTTPException

from api import external_sessions as api
from database import Database
from external_sessions.base import ExternalSessionDetail, ExternalMessage
from external_sessions.claude import ClaudeProvider
from services import external_session_import as importer


@pytest_asyncio.fixture
async def env(tmp_path, monkeypatch):
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        for pid in ("p","q"):
            await db.insert("projects", dict(id=pid,name=pid,git_repo_path=pid,created_at="now",updated_at="now"))
        detail = ExternalSessionDetail(id="s",provider="claude",title="笔记",messages=[
            ExternalMessage(id="1",role="user",content="上半句",created_at="2099-01-01T12:00:00"),
            ExternalMessage(id="2",role="user",content="下半句",images=[{"uuid":"pic"}]),
            ExternalMessage(id="3",role="assistant",kind="thinking",content="不导入"),
            ExternalMessage(id="4",role="assistant",content="答复")])
        source = tmp_path/"image.png"
        source.write_bytes(b"\x89PNG\r\n\x1a\nfixture")
        provider = SimpleNamespace(get_session=lambda sid,roots: detail if roots==["p"] and sid=="s" else None,
                                   get_image=Mock(return_value=source))
        attach = AsyncMock()
        monkeypatch.setitem(api.PROVIDERS,"claude",provider)
        monkeypatch.setattr(api,"db",db)
        monkeypatch.setattr(importer,"BASE_DIR",tmp_path)
        monkeypatch.setattr(importer.material_registry,"attach_urls",attach)
        yield db, provider, attach, tmp_path
    finally:
        await db.disconnect()


@pytest.mark.asyncio
async def test_failed_message_rolls_back_session_and_only_new_copies(env):
    db, provider, attach, root = env
    await db.execute("CREATE TRIGGER deny BEFORE INSERT ON chat_messages WHEN new.role='assistant' "
                     "BEGIN SELECT RAISE(ABORT,'deny'); END")
    req = api.ImportExternalSessionRequest(scope="last_days",days=4)
    with pytest.raises(sqlite3.IntegrityError):
        await api.import_external_session("p","claude","s",req)
    assert not await db.fetch_all("SELECT id FROM chat_sessions WHERE project_id IS NOT NULL")
    assert not await db.fetch_all("SELECT id FROM chat_messages")
    assert not list((root/"chat_images").rglob("*.png")) and (root/"image.png").is_file()
    attach.assert_not_called()
    await db.execute("DROP TRIGGER deny")
    result = await api.import_external_session("p","claude","s",req)
    assert result["message_count"] == 2 and result["title"] == "笔记 · Claude Code 导入"
    rows = await db.fetch_all("SELECT content,images_json FROM chat_messages ORDER BY rowid")
    assert [r["content"] for r in rows] == ["上半句\n下半句","答复"]
    assert attach.await_args.kwargs["urls"] == json.loads(rows[0]["images_json"])


@pytest.mark.asyncio
async def test_details_images_and_import_share_project_visibility(env):
    db, provider, attach, _ = env
    for route in (api.get_external_session("q","claude","s"),api.get_external_session_image("q","claude","s","pic"),
                  api.import_external_session("q","claude","s",api.ImportExternalSessionRequest()),
                  api.get_external_session_image("p","claude","s","unlisted")):
        with pytest.raises(HTTPException) as exc:
            await route
        assert exc.value.status_code == 404
    provider.get_image.assert_not_called()
    assert not await db.fetch_all("SELECT id FROM chat_sessions WHERE project_id IS NOT NULL")


def test_same_external_filename_in_two_workspaces(tmp_path):
    for pid in ("p","q"):
        folder = tmp_path/"projects"/pid
        folder.mkdir(parents=True)
        (folder/"same.jsonl").write_text(json.dumps(dict(type="user",cwd=str(tmp_path/pid),timestamp="2026-01-01T12:00:00Z",
                                             message={"content":pid})),encoding="utf8")
    provider = ClaudeProvider(user_dir=tmp_path)
    for pid in ("p","q"):
        assert provider.get_session("same",[str(tmp_path/pid)]).messages[0].content == pid
    assert provider.get_session("same",[]) is None
