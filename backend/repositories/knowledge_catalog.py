"""知识索引的浏览、全文检索及按文件名查找；查询在调用方的连接上执行。"""
from sqlite3 import DatabaseError


# 与展示层相同：系统文档位于全局，并带有大小写精确、下划线为字面的前缀。
_SYSTEM_NAME = "(ki.filename GLOB 'sys_docs__*' OR ki.filename GLOB 'sys_devnotes__*')"
_SYSTEM = f"ki.project_id IS NULL AND {_SYSTEM_NAME}"
_GLOBAL = f"ki.project_id IS NULL AND NOT {_SYSTEM_NAME}"
_FIELDS = "ki.id, ki.filename, ki.project_id, ki.agent_scope, ki.used_count, ki.updated_at, length(ki.content) AS size"
_TABLE = "knowledge_index ki"
_FTS = "knowledge_fts JOIN knowledge_index ki ON knowledge_fts.rowid = ki.id"


class CatalogSearchError(Exception):
    pass


async def system_documents(store):
    return await store.fetch_all(
        f"SELECT ki.filename, length(ki.content) AS size, ki.updated_at FROM {_TABLE} WHERE {_SYSTEM} ORDER BY ki.filename"
    )


async def statistics(store):
    return await store.fetch_one(f"""
        SELECT COUNT(*) AS total,
               COUNT(*) FILTER (WHERE {_SYSTEM}) AS system_count,
               COUNT(*) FILTER (WHERE {_GLOBAL}) AS global_count,
               COUNT(ki.project_id) AS project_count,
               COALESCE(SUM(length(ki.content)), 0) AS total_chars,
               COALESCE(SUM(ki.used_count), 0) AS total_hits FROM {_TABLE}""")


def _selection(scope, project_id):
    if scope == "system":
        return _SYSTEM, []
    if scope == "global":
        return _GLOBAL, []
    if scope == "project":
        return ("ki.project_id = ?", [project_id]) if project_id else ("ki.project_id IS NOT NULL", [])
    return "1=1", []


async def page(store, query, scope, project_id, sort, limit, offset):
    where, args = _selection(scope, project_id)
    source, excerpt, order = _TABLE, "NULL", "ki.updated_at DESC"
    if query:
        source, excerpt = _FTS, "snippet(knowledge_fts, 0, '**', '**', '...', 48)"
        where, args = f"knowledge_fts MATCH ? AND {where}", [query, *args]
        if sort == "rank":
            order = "rank"
    if sort == "hits":
        order = "ki.used_count DESC, ki.updated_at DESC"
    try:
        rows = await store.fetch_all(
            f"SELECT {_FIELDS}, ki.confidence, {excerpt} AS snippet FROM {source} WHERE {where} "
            f"ORDER BY {order}, ki.id LIMIT ? OFFSET ?", (*args, limit, offset))
        count = await store.fetch_one(f"SELECT COUNT(*) AS c FROM {source} WHERE {where}", tuple(args))
    except DatabaseError as exc:
        if not query:
            raise
        raise CatalogSearchError(str(exc)) from exc
    return rows, count["c"]


async def search(store, query, project_id, limit):
    where, args = (" AND (ki.project_id = ? OR ki.project_id IS NULL)", [project_id]) if project_id else ("", [])
    try:
        return await store.fetch_all(
            f"SELECT ki.filename, ki.project_id, snippet(knowledge_fts, 0, '**', '**', '...', 40) AS snippet "
            f"FROM {_FTS} WHERE knowledge_fts MATCH ?{where} ORDER BY rank LIMIT ?", (query, *args, limit))
    except DatabaseError as exc:
        raise CatalogSearchError(str(exc)) from exc


async def find_name(store, candidates, stem, project_id):
    # 优先顺序：首个匹配的候选名、同名项目副本、再按带 __ 分隔符的字面后缀查找。
    marks = ", ".join("?" for _ in candidates)
    preference = "CASE ki.filename " + " ".join(f"WHEN ? THEN {i}" for i in range(len(candidates))) + " END"
    scope, project_args = (" AND (ki.project_id = ? OR ki.project_id IS NULL)", [project_id]) if project_id else ("", [])
    project_order = "CASE WHEN ki.project_id = ? THEN 0 ELSE 1 END, " if project_id else ""
    row = await store.fetch_one(
        f"SELECT {_FIELDS} FROM {_TABLE} WHERE ki.filename IN ({marks}){scope} "
        f"ORDER BY {preference}, {project_order}ki.id LIMIT 1",
        (*candidates, *project_args, *candidates, *project_args))
    if row:
        return row
    # 使用 substr 避免把请求中的 _ 和 % 当成 SQLite LIKE 通配符。
    suffix = "__" + stem
    return await store.fetch_one(
        f"SELECT {_FIELDS} FROM {_TABLE} WHERE (ki.filename = ? OR substr(ki.filename, -length(?)) = ? COLLATE NOCASE "
        f"OR substr(ki.filename, -length(?)) = ? COLLATE NOCASE){scope} "
        f"ORDER BY {project_order}length(ki.filename), ki.id LIMIT 1",
        (stem, suffix, suffix, suffix + ".md", suffix + ".md", *project_args, *project_args))


async def by_id(store, doc_id):
    return await store.fetch_one(
        f"SELECT {_FIELDS}, ki.confidence, ki.content FROM {_TABLE} WHERE ki.id = ?", (doc_id,))
