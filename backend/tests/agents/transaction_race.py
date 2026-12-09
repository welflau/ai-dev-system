"""在下一次写事务取得锁之前插入竞争执行；竞争者仍走真实的数据库写入。"""
from contextlib import asynccontextmanager


def before_next_transaction(monkeypatch, store, other):
    real = store.transaction
    pending = True

    @asynccontextmanager
    async def race():
        nonlocal pending
        if pending:
            pending = False
            await other()
        async with real() as conn:
            yield conn
    monkeypatch.setattr(store, "transaction", race)
