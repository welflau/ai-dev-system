"""系统设置共用默认值；一次提交的多个键共同生效。"""
from utils import now_iso

DEFAULTS = {
    "projects_default_dir": r"F:\ADS_Projects",
    "github_default_org": "AiDS-Projects",
}


async def get(store, key):
    row = await store.fetch_one("SELECT value FROM system_settings WHERE key=?", (key,))
    return row["value"] if row else DEFAULTS.get(key, "")


async def all_values(store):
    rows = await store.fetch_all("SELECT key,value FROM system_settings")
    return {**DEFAULTS, **{r["key"]: r["value"] for r in rows}}


async def save(store, values):
    if values:
        timestamp = now_iso()
        async with store.transaction() as conn:
            await conn.executemany(
                "INSERT INTO system_settings(key,value,updated_at) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
                [(key, value, timestamp) for key, value in values.items()])
    return list(values)
