"""从无版本库升级、跨进程写锁、失败重试以及事务取消。仅使用临时 SQLite。"""
import asyncio
from contextlib import asynccontextmanager

import pytest

import db_migrations
from database import Database

pytestmark = pytest.mark.asyncio


@asynccontextmanager
async def opened(path):
    store = Database(str(path))
    await store.connect()
    try:
        yield store
    finally:
        await store.disconnect()


async def version(db):
    return (await db.fetch_one("PRAGMA user_version"))["user_version"]


async def test_failed_bootstrap_is_atomic_and_can_retry(tmp_path, monkeypatch):
    async with opened(tmp_path / "legacy.db") as db:
        await db.execute("CREATE TABLE saved_note (body TEXT)")
        await db.execute("INSERT INTO saved_note VALUES (?)", ("保留这一行",))
        # 在全部真实补列和触发器完成后制造故障。
        async def interrupted(conn):
            await db_migrations.migrate_v1(conn)
            raise RuntimeError("升级中断")

        with monkeypatch.context() as patch:
            patch.setattr(db_migrations, "MIGRATIONS", (interrupted,))
            with pytest.raises(RuntimeError, match="升级中断"):
                await db.init_tables()
        assert await version(db) == 0
        assert await db.fetch_one("SELECT body FROM saved_note") == {"body": "保留这一行"}
        assert not await db.fetch_one("SELECT name FROM sqlite_master WHERE name='projects'")
        await db.init_tables()
        assert await version(db) == len(db_migrations.MIGRATIONS)
        assert await db.fetch_one("SELECT id FROM projects WHERE id='__global__'")


async def test_newer_db_rejected_before_bootstrap(tmp_path):
    async with opened(tmp_path / "future.db") as db:
        await db.execute("PRAGMA user_version=1000")
        with pytest.raises(RuntimeError, match="1000"):
            await db.init_tables()
        assert await version(db) == 1000
        assert await db.fetch_all("SELECT name FROM sqlite_master") == []


async def test_two_connections_apply_next_version_once(tmp_path, monkeypatch):
    path = tmp_path / "shared.db"
    async with opened(path) as first, opened(path) as second:
        await first.init_tables()

        async def v2(conn):
            await conn.execute("CREATE TABLE added_by_v2 (memo TEXT)")
            await conn.execute("INSERT INTO added_by_v2 VALUES ('只升级一次')")

        monkeypatch.setattr(db_migrations, "MIGRATIONS", (*db_migrations.MIGRATIONS, v2))
        await asyncio.gather(first.init_tables(), second.init_tables())
        assert await version(second) == len(db_migrations.MIGRATIONS)
        # 即使不再改结构，启动时的保留项目仍要补回。
        await first.delete("projects", "id=?", ("__global__",))
        await second.init_tables()
        assert await second.fetch_all("SELECT memo FROM added_by_v2") == [{"memo": "只升级一次"}]
        assert await first.fetch_one("SELECT id FROM projects WHERE id='__global__'")


@pytest.mark.parametrize("already_added", [False, True])
async def test_preexisting_v1_project_acquires_nullable_policy_without_data_loss(tmp_path, already_added):
    async with opened(tmp_path / "registered.db") as db:
        await db.execute("CREATE TABLE projects (id TEXT PRIMARY KEY, mode TEXT)")
        await db.execute("CREATE TABLE llm_conversations (id TEXT PRIMARY KEY)")
        await db.execute("INSERT INTO llm_conversations VALUES ('historical-reply')")
        await db.execute("INSERT INTO projects VALUES ('existing', 'manual')")
        if already_added:
            await db.execute("ALTER TABLE projects ADD COLUMN git_workflow TEXT")
            await db.execute("ALTER TABLE projects ADD COLUMN git_auto_push INTEGER")
            await db.execute("UPDATE projects SET git_workflow='local', git_auto_push=0")
        await db.execute("PRAGMA user_version=1")
        await db_migrations.apply_schema(db._db, "")
        assert await version(db) == len(db_migrations.MIGRATIONS)
        assert await db.fetch_one("SELECT dispatch_run_id FROM llm_conversations WHERE id='historical-reply'") == {"dispatch_run_id":None}
        row = await db.fetch_one("SELECT * FROM projects WHERE id='existing'")
        assert row == dict(id="existing", mode="manual", git_workflow="local" if already_added else None,
                           git_auto_push=0 if already_added else None)


async def test_cancelled_transaction_rolls_back_and_releases_writer(tmp_path):
    async with opened(tmp_path / "cancelled.db") as db:
        await db.execute("CREATE TABLE entries (memo TEXT)")
        entered = asyncio.Event()

        async def writer():
            async with db.transaction() as conn:
                await conn.execute("INSERT INTO entries VALUES ('撤回')")
                entered.set()
                await asyncio.Future()

        task = asyncio.create_task(writer())
        try:
            await asyncio.wait_for(entered.wait(), 3)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        async with db.write_transaction() as conn:
            with pytest.raises(RuntimeError, match="嵌套"):
                async with db.transaction():
                    pytest.fail("不应打开嵌套事务")
            await conn.execute("INSERT INTO entries VALUES ('提交')")
        assert await db.fetch_all("SELECT memo FROM entries") == [{"memo": "提交"}]
