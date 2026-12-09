"""用户级安装记录与项目级记录分别管理；移除记录不删除磁盘文件。"""
import json

from utils import generate_id, now_iso


async def user_records(store):
    return await store.fetch_all("SELECT * FROM user_packs ORDER BY installed_at DESC")


async def user_names(store):
    return {row["pack_name"] for row in await store.fetch_all("SELECT pack_name FROM user_packs")}


async def record_user_install(store, name, targets, root):
    values = {"installed_at": now_iso(), "targets": json.dumps(targets, ensure_ascii=False), "install_root": root}
    if await store.fetch_one("SELECT id FROM user_packs WHERE pack_name=?", (name,)):
        await store.update("user_packs", values, "pack_name=?", (name,))
    else:
        await store.insert("user_packs", {"id": generate_id("UPK"), "pack_name": name, **values})


async def remove_user_record(store, name):
    await store.delete("user_packs", "pack_name=?", (name,))


async def project_records(store, project_id):
    return await store.fetch_all("SELECT * FROM project_packs WHERE project_id=? ORDER BY installed_at DESC",
                                 (project_id,))


async def project_names(store, project_id):
    rows = await store.fetch_all("SELECT pack_name FROM project_packs WHERE project_id=?", (project_id,))
    return [row["pack_name"] for row in rows]


async def _refresh_project_cache(store, project_id, timestamp):
    names = await project_names(store, project_id)
    await store.update("projects", {"installed_packs": json.dumps(names, ensure_ascii=False), "updated_at": timestamp},
                       "id=?", (project_id,))


async def record_project_install(store, project_id, name, targets):
    key = (project_id, name)
    existing = await store.fetch_one("SELECT id FROM project_packs WHERE project_id=? AND pack_name=?", key)
    now = now_iso()
    if existing:
        await store.update("project_packs", {"installed_at": now, "targets": json.dumps(targets)},
                           "project_id=? AND pack_name=?", key)
    else:
        await store.insert("project_packs", {"id": generate_id("PKG"), "project_id": project_id, "pack_name": name,
                           "installed_at": now, "targets": json.dumps(targets, ensure_ascii=False)})
    await _refresh_project_cache(store, project_id, now)


async def remove_project_record(store, project_id, name):
    await store.delete("project_packs", "project_id=? AND pack_name=?", (project_id, name))
    await _refresh_project_cache(store, project_id, now_iso())


async def append_activity(store, project_id, action, message, level):
    event = {"id": generate_id("LOG"), "agent_type": "ConfigPack", "action": action,
             "detail": json.dumps({"message": message}, ensure_ascii=False), "level": level, "created_at": now_iso()}
    await store.insert("ticket_logs", {**event, "project_id": project_id})
    return event


async def ue_workspaces(store):
    return await store.fetch_all(
        'SELECT p.git_repo_path FROM projects p JOIN project_packs pp ON pp.project_id = p.id WHERE '
        "pp.pack_name = 'ue5-dev' AND p.git_repo_path IS NOT NULL AND p.git_repo_path != ''",
    )
