"""Agent 记忆的搜索、导入和导出；导出不包含公共记忆。"""


async def visible(store, project_id, query=""):
    fields = "SELECT type, title, content, created_at FROM agent_memory "
    scope = "WHERE (project_id = ? OR project_id IS NULL) "
    if query:
        return await store.fetch_all(fields + scope + "AND (title LIKE ? OR content LIKE ?) "
                                     "ORDER BY created_at DESC LIMIT 10", (project_id, f"%{query}%", f"%{query}%"))
    return await store.fetch_all(fields + scope + "ORDER BY created_at DESC LIMIT 20", (project_id,))


async def export_project(store, project_id):
    return await store.fetch_all("SELECT type, title, content, created_at FROM agent_memory "
                                 "WHERE project_id = ? ORDER BY created_at DESC", (project_id,))


async def find_title(store, project_id, title):
    return await store.fetch_one("SELECT id FROM agent_memory WHERE project_id=? AND title=?", (project_id, title))


async def add_imported(store, record):
    return await add(store, record)


async def list_panel(store, project_id, query, kind, limit):
    sql = ("SELECT id,type,title,content,agent_type,created_at FROM agent_memory "
           "WHERE project_id IN (?, '__global__')")
    params = [project_id]
    if query:
        sql += " AND (title LIKE ? OR content LIKE ?)"
        params.extend((f"%{query}%", f"%{query}%"))
    elif kind and kind != "all":
        sql += " AND type=?"
        params.append(kind)
    return await store.fetch_all(sql + " ORDER BY created_at DESC LIMIT ?", (*params, limit))


async def delete_visible(store, project_id, memory_id):
    await store.delete("agent_memory", "id=? AND project_id IN (?, '__global__')", (memory_id,project_id))


async def add(store, fields):
    return await store.insert("agent_memory", fields)
