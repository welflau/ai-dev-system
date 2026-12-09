"""项目查询。使用调用方的连接，保持测试和事务的作用域。"""
from __future__ import annotations

import json
import logging

from project_traits import parse_traits
from typing import TYPE_CHECKING

from utils import now_iso

if TYPE_CHECKING:
    from database import Database


async def get_project(store: Database, project_id: str) -> dict | None:
    """完整项目行；保留原始 JSON 列。不存在时返回 None。"""
    return await store.fetch_one("SELECT * FROM projects WHERE id = ?", (project_id,))


async def get_identity(store: Database, project_id: str) -> dict | None:
    return await store.fetch_one("SELECT id FROM projects WHERE id = ?", (project_id,))


async def project_exists(store: Database, project_id: str) -> bool:
    return bool(await get_identity(store, project_id))


async def find_repo_location(store: Database, project_id: str) -> dict | None:
    """缺少项目与已建项目尚未配置路径，在部分 HTTP 接口是不同的结果。"""
    return await store.fetch_one("SELECT git_repo_path FROM projects WHERE id = ?", (project_id,))


async def repo_and_traits(store: Database, project_id: str) -> dict | None:
    return await store.fetch_one("SELECT git_repo_path, traits FROM projects WHERE id = ?", (project_id,))


async def named_repo(store: Database, project_id: str) -> dict | None:
    return await store.fetch_one("SELECT git_repo_path, name FROM projects WHERE id = ?", (project_id,))


async def workspace_config(store: Database, project_id: str) -> dict | None:
    return await store.fetch_one("SELECT git_repo_path, name, traits FROM projects WHERE id = ?", (project_id,))


async def get_repo_path(
    store: Database, project_id: str, *, missing: str | None = None,
) -> str | None:
    row = await find_repo_location(store, project_id)
    return (row or {}).get("git_repo_path", missing)


async def find_trait_column(store: Database, project_id: str) -> dict | None:
    """只取 traits，保留缺项目与已有空列的区别。"""
    return await store.fetch_one("SELECT traits FROM projects WHERE id = ?", (project_id,))


def decode_trait_json(raw):
    """解码原始 JSON；保留 JSON 标量/对象，错误交给调用方选择回退。"""
    return json.loads(raw)


def trait_array(raw) -> list:
    """展示和阶段匹配接受 JSON 数组或已解码列表；坏列、标量等价于空数组。"""
    if isinstance(raw, str):
        try:
            raw = decode_trait_json(raw)
        except ValueError:
            return []
    return raw if isinstance(raw, list) else []


async def get_traits(store: Database, project_id: str) -> list:
    """读取 JSON 数组；缺项或非数组返回空列表，非法 JSON 交给调用方原有的错误处理。"""
    row = await find_trait_column(store, project_id)
    traits = decode_trait_json((row or {}).get("traits") or "[]")
    return traits if isinstance(traits, list) else []


async def latest_workspace_id(store):
    return await store.fetch_one("SELECT id FROM projects WHERE id != '__global__' ORDER BY created_at DESC LIMIT 1")


async def workspace_paths(store, project_id):
    return await store.fetch_one("SELECT git_repo_path, extra_paths FROM projects WHERE id=?", (project_id,))


async def by_repo_path(store, path):
    return await store.fetch_one("SELECT id, name FROM projects WHERE git_repo_path=?", (path,))

async def knowledge_scan_config(store, project_id):
    return await store.fetch_one("SELECT git_repo_path, knowledge_scan_paths FROM projects WHERE id = ?", (project_id,))


async def update_knowledge_scan_config(store, project_id, paths):
    return await store.update("projects", {"knowledge_scan_paths": json.dumps(paths, ensure_ascii=False),
                                           "updated_at": now_iso()}, "id = ?", (project_id,))



async def chat_traits(store, project_id: str) -> list[str]:
    """聊天路由接受老项目的逗号分隔类型；元数据暂不可读时保留原有兜底。"""
    if not project_id:
        return []
    try:
        row = await find_trait_column(store, project_id)
        return parse_traits((row or {}).get("traits"))
    except Exception:
        logging.getLogger(__name__).warning("项目类型读取失败: %s", project_id, exc_info=True)
        return []


async def list_workspaces(store):
    return await store.fetch_all("SELECT * FROM projects WHERE id != '__global__' ORDER BY created_at DESC")


async def identity_and_name(store, project_id):
    return await store.fetch_one("SELECT id, name FROM projects WHERE id=?", (project_id,))


async def set_origin_url(store, project_id, url):
    return await store.update("projects", {"git_remote_url":url,"updated_at":now_iso()}, "id=?", (project_id,))


async def set_push_remote(store, project_id, name):
    return await store.update("projects", {"git_push_remote":name,"updated_at":now_iso()}, "id=?", (project_id,))


async def change_remote(store, project_id, name, url):
    """合并本次变动；两个同时添加的 remote 不应互相覆盖。"""
    async with store.transaction() as conn:
        async with conn.execute("SELECT git_remotes FROM projects WHERE id=?", (project_id,)) as cur:
            row = await cur.fetchone()
        if not row:
            return
        remotes = [r for r in json.loads(row["git_remotes"] or "[]") if r.get("name") != name]
        if url is not None:
            remotes.append({"name":name, "url":url})
        await conn.execute(
            """UPDATE projects SET git_remotes=?,git_remote_url=CASE WHEN ?='origin' AND ? IS NOT NULL
                      THEN ? ELSE git_remote_url END,updated_at=? WHERE id=?""",
            (json.dumps(remotes), name, url, url, now_iso(), project_id),
        )


async def add_workspace(store, data):
    return await store.insert("projects", data)


async def brief_for_chat(store):
    return await store.fetch_all(
        "SELECT id,name,status,tech_stack,description,created_at FROM projects WHERE id!='__global__' ORDER BY created_at DESC LIMIT 20")


async def all_workspace_paths(store):
    return await store.fetch_all("SELECT git_repo_path,extra_paths FROM projects")


async def engine_location(store, project_id):
    return await store.fetch_one("SELECT id,ue_engine_path FROM projects WHERE id=?", (project_id,))


async def update_fields(store, project_id, values):
    return await store.update("projects", values, "id=?", (project_id,))


def confidence_object(raw):
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


async def replace_traits(store, pid, traits, provided, preset_id):
    async with store.transaction() as conn:
        async with conn.execute("SELECT traits_confidence FROM projects WHERE id=?", (pid,)) as cur:
            row = await cur.fetchone()
        if row is None:
            return None
        previous = confidence_object(row["traits_confidence"])
        confidence = dict(provided) if provided else {
            t: previous.get(t, {"score":1.0, "source":"manual_edit", "evidence":"用户在项目特征页手动添加"}) for t in traits}
        await conn.execute("UPDATE projects SET traits=?,traits_confidence=?,preset_id=?,updated_at=? WHERE id=?",
                           (json.dumps(traits,ensure_ascii=False),json.dumps(confidence,ensure_ascii=False),preset_id,now_iso(),pid))
    return confidence


async def sync_current_origin(store, pid, url):
    """外部 Git 调用结束后只合并仍是当前配置的 origin，保留期间写入的其他 remote。"""
    async with store.transaction() as conn:
        async with conn.execute("SELECT git_remotes FROM projects WHERE id=? AND git_remote_url=?", (pid,url)) as cur:
            row = await cur.fetchone()
        if not row:
            return
        remotes = json.loads(row["git_remotes"] or "[]")
        origins = [remote for remote in remotes if remote.get("name") == "origin"]
        for remote in origins:
            remote["url"] = url
        if not origins:
            remotes.insert(0, {"name":"origin","url":url})
        await conn.execute("UPDATE projects SET git_remotes=? WHERE id=?", (json.dumps(remotes),pid))


async def ue_build_settings(store, project_id):
    return await store.fetch_one(
        """SELECT ue_engine_path, ue_engine_version, ue_engine_type,
                          uproject_path, ue_target_name, ue_target_platform, ue_target_config
                   FROM projects WHERE id = ?""",
        (project_id,),
    )


async def active_traits(store):
    return await store.fetch_all(
        "SELECT id, traits FROM projects WHERE status = 'active'",
    )


async def repository_settings(store):
    return await store.fetch_all(
        'SELECT id, git_repo_path, git_remote_url, git_remotes, git_push_remote FROM projects',
    )


async def restore_remote_list(store, git_remotes, *, project_id):
    return await store.update("projects", {"git_remotes": git_remotes}, "id = ?", (project_id,))
