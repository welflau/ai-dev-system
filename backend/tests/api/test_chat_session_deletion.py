"""通过完整路由删除内存库中的会话；素材文件只写入本用例的临时目录。"""
import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio

import main
from database import db
from materials import registry

PROJECT = "/api/projects/alpha/chat/sessions"
GLOBAL = "/api/chat/sessions"
SEED = Path(__file__).with_name("fixtures") / "chat_session_deletion.sql"
pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def client(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "db_path", ":memory:")
    monkeypatch.setattr(db, "_db", None)
    monkeypatch.setattr(db, "_write_lock", asyncio.Lock())
    monkeypatch.setattr(registry, "MATERIALS_ROOT", tmp_path / "materials")
    await db.connect()
    try:
        await db.init_tables()
        await db._db.executescript(SEED.read_text(encoding="utf8"))
        transport = httpx.ASGITransport(app=main.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c
    finally:
        await db.disconnect()


async def ids(table):
    return {row["id"] for row in await db.fetch_all(f"SELECT id FROM {table}")}


@pytest.mark.parametrize("base,sid,removed", [(PROJECT, "a", {"ma", "ma2"}), (GLOBAL, "g", {"mg"})])
async def test_delete_only_owned_session_messages_and_temporary_files(client, base, sid, removed):
    async def attach(session, **kwargs):
        rec = await registry.material_registry.attach(session_id=session, name="sample.txt", **kwargs)
        return rec["id"], registry.abs_from_rel(rec["rel_path"])

    _, scratch_file = await attach(sid, content=b"draft")
    _, promoted_file = await attach(sid, content=b"keep", status="promoted")
    kept, kept_file = await attach("a-keep", content=b"other")
    sessions, messages = await ids("chat_sessions"), await ids("chat_messages")
    response = await client.delete(f"{base}/{sid}")
    assert response.status_code == 200 and response.json() == {"ok": True}
    assert await ids("chat_sessions") == sessions - {sid}
    assert await ids("chat_messages") == messages - removed
    assert await ids("session_materials") == {kept}
    assert not scratch_file.exists() and promoted_file.read_bytes() == b"keep" and kept_file.read_bytes() == b"other"
    again = await client.delete(f"{base}/{sid}")
    assert again.status_code == 404 and again.json() == {"detail": "会话不存在"}


@pytest.mark.parametrize("url", [PROJECT + "/g", GLOBAL + "/a", "/api/projects/beta/chat/sessions/a",
                                 PROJECT + "/missing", GLOBAL + "/missing"])
async def test_wrong_owner_or_missing_session_has_no_side_effects(client, monkeypatch, url):
    cleanup = AsyncMock()
    monkeypatch.setattr(registry.material_registry, "delete_session", cleanup)
    sessions, messages = await ids("chat_sessions"), await ids("chat_messages")
    response = await client.delete(url)
    assert response.status_code == 404 and response.json() == {"detail": "会话不存在"}
    cleanup.assert_not_awaited()
    assert await ids("chat_sessions") == sessions and await ids("chat_messages") == messages


@pytest.mark.parametrize("base,sid,removed", [(PROJECT, "a", {"ma", "ma2"}), (GLOBAL, "g", {"mg"})])
async def test_cleanup_error_still_allows_chat_deletion(client, monkeypatch, base, sid, removed):
    cleanup = AsyncMock(side_effect=OSError("temporary cleanup failure"))
    monkeypatch.setattr(registry.material_registry, "delete_session", cleanup)
    sessions, messages = await ids("chat_sessions"), await ids("chat_messages")
    response = await client.delete(f"{base}/{sid}")
    cleanup.assert_awaited_once_with(sid)
    assert response.status_code == 200 and response.json() == {"ok": True}
    assert await ids("chat_sessions") == sessions - {sid} and await ids("chat_messages") == messages - removed


@pytest.mark.parametrize("base,sid", [(PROJECT, "a"), (GLOBAL, "g")])
@pytest.mark.parametrize("table", ["chat_sessions", "chat_messages"])
async def test_sql_failure_keeps_chat_and_materials_for_retry(client, base, sid, table):
    rec = await registry.material_registry.attach(session_id=sid, name="retry.txt", content=b"keep")
    path = registry.abs_from_rel(rec["rel_path"])
    sessions, messages = await ids("chat_sessions"), await ids("chat_messages")
    await db.execute(f"CREATE TRIGGER stop_sample BEFORE DELETE ON {table} "
                     "BEGIN SELECT RAISE(ABORT, 'simulated database failure'); END")
    assert (await client.delete(f"{base}/{sid}")).status_code == 500
    assert await ids("chat_sessions") == sessions and await ids("chat_messages") == messages
    assert await ids("session_materials") == {rec["id"]} and path.read_bytes() == b"keep"
    await db.execute("DROP TRIGGER stop_sample")
    assert (await client.delete(f"{base}/{sid}")).status_code == 200
    assert not path.exists()


@pytest.mark.parametrize("base,removed,removed_messages", [
    (PROJECT, {"a", "a-keep"}, {"ma", "ma2", "ma-keep"}),
    (GLOBAL, {"g", "default_global"}, {"mg"}),
])
async def test_clear_only_scoped_chat_and_materials(client, base, removed, removed_messages):
    sessions, messages = await ids("chat_sessions"), await ids("chat_messages")
    files = {}
    for sid in sessions:
        rec = await registry.material_registry.attach(session_id=sid, name="sample.txt", content=b"sample")
        files[sid] = (rec["id"], registry.abs_from_rel(rec["rel_path"]))
    response = await client.delete(f"{base}/all")
    assert response.status_code == 200 and response.json() == {"deleted": len(removed)}
    assert await ids("chat_sessions") == sessions - removed
    assert await ids("chat_messages") == messages - removed_messages
    assert await ids("session_materials") == {mid for sid, (mid, _) in files.items() if sid not in removed}
    assert {sid for sid, (_, path) in files.items() if path.is_file()} == sessions - removed
    again = await client.delete(f"{base}/all")
    assert again.status_code == 200 and again.json() == {"deleted": 0}


@pytest.mark.parametrize("base,targets,late", [(PROJECT, ["a", "a-keep"], "a-keep"),
                                              (GLOBAL, ["default_global", "g"], "g")])
@pytest.mark.parametrize("table,column", [("chat_sessions", "id"), ("chat_messages", "session_id")])
async def test_clear_sql_failure_rolls_back_whole_scope(client, base, targets, late, table, column):
    paths = []
    for sid in targets:
        rec = await registry.material_registry.attach(session_id=sid, name="keep.txt", content=b"keep")
        paths.append(registry.abs_from_rel(rec["rel_path"]))
    tables = ["chat_sessions", "chat_messages", "session_materials"]
    before = [await ids(t) for t in tables]
    # 只拒绝一条指定会话；其他会话的删除语句本来可以成功。
    await db.execute(f"CREATE TRIGGER stop_sample BEFORE DELETE ON {table} WHEN OLD.{column} = '{late}' "
                     "BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END")
    assert (await client.delete(f"{base}/all")).status_code == 500
    assert [await ids(t) for t in tables] == before
    assert all(p.read_bytes() == b"keep" for p in paths)
    await db.execute("DROP TRIGGER stop_sample")
    retry = await client.delete(f"{base}/all")
    assert retry.status_code == 200 and retry.json() == {"deleted": len(targets)}
    assert all(not p.exists() for p in paths)


@pytest.mark.parametrize("base,targets,fail", [(PROJECT, {"a", "a-keep"}, "a"),
                                              (GLOBAL, {"g", "default_global"}, "default_global")])
async def test_material_error_does_not_prevent_other_cleanups(client, monkeypatch, base, targets, fail):
    async def cleanup(sid):
        if sid == fail:
            raise OSError("synthetic cleanup failure")

    calls = AsyncMock(side_effect=cleanup)
    monkeypatch.setattr(registry.material_registry, "delete_session", calls)
    before = await ids("chat_sessions")
    response = await client.delete(f"{base}/all")
    assert response.status_code == 200 and response.json() == {"deleted": len(targets)}
    assert sorted(call.args[0] for call in calls.await_args_list) == sorted(targets)
    assert await ids("chat_sessions") == before - targets


@pytest.mark.parametrize("base", [PROJECT, GLOBAL])
async def test_two_clear_requests_count_each_session_once(client, base):
    first, second = await asyncio.gather(client.delete(f"{base}/all"), client.delete(f"{base}/all"))
    assert first.status_code == second.status_code == 200
    assert sorted([first.json()["deleted"], second.json()["deleted"]]) == [0, 2]
