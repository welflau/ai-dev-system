"""CI 状态转换：同一项目内，只有仍处于预期状态的构建能推进。"""
from utils import now_iso


async def claim(store, project_id, build_id):
    return bool(await store.update(
        "ci_builds", {"status": "running", "started_at": now_iso()},
        "project_id=? AND id=? AND status='pending'", (project_id, build_id),
    ))


async def running(store, project_id, build_id):
    return bool(await store.fetch_one(
        "SELECT 1 FROM ci_builds WHERE project_id=? AND id=? AND status='running'",
        (project_id, build_id),
    ))


async def update_running(store, project_id, build_id, fields):
    return bool(await store.update(
        "ci_builds", fields, "project_id=? AND id=? AND status='running'", (project_id, build_id),
    ))


async def cancel(store, project_id, build_id):
    return bool(await store.update(
        "ci_builds", {"status": "cancelled", "completed_at": now_iso()},
        "project_id=? AND id=? AND status IN ('pending','running')", (project_id, build_id),
    ))
