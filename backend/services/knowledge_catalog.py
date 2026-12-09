"""索引目录、聊天文档链接和正文预览使用同一套归属与展示名。"""
from repositories import knowledge_catalog as catalog


def _label(row):
    filename = row["filename"] or ""
    if row.get("project_id") is not None:
        return "project", "project", filename
    for prefix, group in (("sys_docs__", "docs"), ("sys_devnotes__", "devnotes")):
        if filename.startswith(prefix):
            return "system", group, filename[len(prefix):]
    return "global", "global", filename


async def system_documents(store):
    result = []
    for row in await catalog.system_documents(store):
        _, group, display = _label(row)
        result.append({**row, "display_name": display, "group": group})
    return result


async def browse(store, query, scope, project_id, sort, limit, offset):
    stats = await catalog.statistics(store)
    rows, total = await catalog.page(store, query, scope, project_id, sort, limit, offset)
    items = []
    for row in rows:
        label, group, display = _label(row)
        items.append({**row, "size": row["size"] or 0, "used_count": row["used_count"] or 0,
                      "scope": label, "group": group, "display_name": display})
    return {"stats": stats, "items": items, "total_filtered": total, "limit": limit, "offset": offset,
            "q": query or None, "scope": scope, "sort": sort}


async def lookup(store, name, project_id):
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    if not base:
        return None
    stem = base.removesuffix(".md")
    names = [base, stem + ".md"]
    names.extend(base.removeprefix(prefix) for prefix in ("sys_docs__", "sys_devnotes__") if base.startswith(prefix))
    names.extend(prefix + tail for prefix in ("sys_docs__", "sys_devnotes__", "") for tail in (stem, stem + ".md"))
    row = await catalog.find_name(store, list(dict.fromkeys(n for n in names if n)), stem, project_id)
    if row is None:
        return None
    _, _, display = _label(row)
    return {**row, "used_count": row["used_count"] or 0, "size": row["size"] or 0,
            "display_name": display.removesuffix(".md")}


async def document(store, doc_id):
    row = await catalog.by_id(store, doc_id)
    if row is None:
        return None
    label, _, display = _label(row)
    content = row["content"] or ""
    truncated = len(content) > 200_000
    return {**row, "scope": label, "display_name": display.removesuffix(".md"), "used_count": row["used_count"] or 0,
            "size": len(content), "truncated": truncated,
            "content": content[:200_000] + ("\n\n...(truncated)" if truncated else "")}
