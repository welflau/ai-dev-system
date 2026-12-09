"""Read-only database health probe."""


async def probe(store):
    return await store.fetch_one("SELECT 1")
