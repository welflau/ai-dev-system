"""读取技能开关并按唯一键更新；项目自定义条目始终属于上传它的项目。"""
import logging
import sqlite3

from utils import generate_id, now_iso

log = logging.getLogger(__name__)


async def global_overrides(store):
    try:
        rows = await store.fetch_all("SELECT skill_id,enabled FROM global_skill_settings")
    except sqlite3.OperationalError:
        log.debug("全局技能设置不可用，采用目录默认值", exc_info=True)
        return {}
    return {r["skill_id"]: bool(r["enabled"]) for r in rows}


async def set_global(store, skill_id, enabled):
    await store.execute("INSERT INTO global_skill_settings(skill_id,enabled,updated_at) VALUES(?,?,?) "
                        "ON CONFLICT(skill_id) DO UPDATE SET enabled=excluded.enabled,updated_at=excluded.updated_at",
                        (skill_id, int(enabled), now_iso()))


async def reset_global(store, skill_id):
    await store.execute("DELETE FROM global_skill_settings WHERE skill_id=?", (skill_id,))


async def project_rows(store, project_id):
    return await store.fetch_all("SELECT skill_id,source,enabled,custom_name,custom_path "
                                 "FROM project_skills WHERE project_id=?", (project_id,))


async def set_project(store, project_id, skill_id, enabled):
    await store.execute("INSERT INTO project_skills(id,project_id,skill_id,source,enabled,created_at) "
                        "VALUES(?,?,?,'global',?,?) ON CONFLICT(project_id,skill_id) DO UPDATE SET enabled=excluded.enabled",
                        (generate_id("psk"), project_id, skill_id, int(enabled), now_iso()))


async def register_custom(store, project_id, skill_id, name, path):
    await store.execute("INSERT INTO project_skills(id,project_id,skill_id,source,enabled,custom_name,custom_path,created_at) "
                        "VALUES(?,?,?,'custom',1,?,?,?) ON CONFLICT(project_id,skill_id) DO UPDATE SET "
                        "source='custom',enabled=1,custom_name=excluded.custom_name,custom_path=excluded.custom_path",
                        (generate_id("psk"), project_id, skill_id, name, path, now_iso()))


async def custom_path(store, project_id, skill_id):
    return await store.fetch_one("SELECT custom_path FROM project_skills WHERE project_id=? AND skill_id=? AND source='custom'",
                                 (project_id, skill_id))


async def remove(store, project_id, skill_id, source):
    await store.execute("DELETE FROM project_skills WHERE project_id=? AND skill_id=? AND source=?",
                        (project_id, skill_id, source))
