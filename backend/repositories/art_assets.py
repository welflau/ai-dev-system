"""美术资产搜索、统计和 UE 导入映射。列表和详情按同一规则解码标签。"""
import json

from utils import now_iso


def asset(row):
    data = dict(row)
    try:
        data["tags"] = json.loads(data.get("tags") or "[]")
    except (TypeError, ValueError):
        data["tags"] = []
    return data


async def search(store, *, keyword, kind, style, source, fmt, limit, offset):
    clauses, args = [], []
    if keyword:
        clauses.append("(name LIKE ? OR tags LIKE ? OR description LIKE ?)")
        args.extend([f"%{keyword}%"] * 3)
    for column, value in (("type", kind), ("style", style), ("source", source), ("format", fmt)):
        if value:
            clauses.append(column + "=?")
            args.append(value)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    rows = await store.fetch_all("SELECT * FROM art_assets" + where + " ORDER BY used_count DESC, added_at DESC LIMIT ? OFFSET ?",
                                 (*args, limit, offset))
    total = await store.fetch_one("SELECT COUNT(*) AS cnt FROM art_assets" + where, tuple(args))
    return {"assets": [asset(r) for r in rows], "total": total["cnt"], "offset": offset, "limit": limit}


async def stats(store):
    total = await store.fetch_one("SELECT COUNT(*) AS cnt FROM art_assets")
    return {"total": total["cnt"],
            "by_type": await store.fetch_all("SELECT type, COUNT(*) AS cnt FROM art_assets GROUP BY type ORDER BY cnt DESC"),
            "by_source": await store.fetch_all("SELECT source, COUNT(*) AS cnt FROM art_assets GROUP BY source ORDER BY cnt DESC"),
            "top_used": await store.fetch_all("SELECT id,name,type,used_count FROM art_assets WHERE used_count>0 ORDER BY used_count DESC LIMIT 10")}


async def get(store, key):
    row = await store.fetch_one("SELECT * FROM art_assets WHERE id=?", (key,))
    return asset(row) if row is not None else None


async def mark_used(store, key):
    await store.execute("UPDATE art_assets SET used_count=used_count+1,last_used_at=? WHERE id=?", (now_iso(), key))


async def ue_imports(store, prefix, limit):
    rows = await store.fetch_all("SELECT * FROM art_assets WHERE ue_path!='' AND ue_path LIKE ? ORDER BY last_used_at DESC LIMIT ?",
                                 (prefix + "%", limit))
    return [asset(r) for r in rows]


async def set_ue_path(store, key, path):
    return await store.update("art_assets", {"ue_path": path, "last_used_at": now_iso()}, "id=?", (key,))
