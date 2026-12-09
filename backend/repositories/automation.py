"""自动化任务与执行历史。运行状态的两张表一起提交后才可通知订阅者。"""
from utils import now_iso


async def list_tasks(store, project_id=None):
    where, args = (" WHERE project_id=?", (project_id,)) if project_id else ("", ())
    return await store.fetch_all("SELECT * FROM automation_tasks" + where + " ORDER BY created_at DESC", args)


async def task(store, key):
    return await store.fetch_one("SELECT * FROM automation_tasks WHERE id=?", (key,))


async def create(store, data):
    await store.insert("automation_tasks", data)
    return await task(store, data["id"])


async def update(store, key, data):
    if await store.update("automation_tasks", data, "id=?", (key,)):
        return await task(store, key)
    return None


async def delete(store, key):
    return await store.delete("automation_tasks", "id=?", (key,))


async def history(store, key, limit):
    return await store.fetch_all("SELECT * FROM automation_runs WHERE task_id=? ORDER BY created_at DESC LIMIT ?",
                                 (key, max(0, min(limit, 50))))


async def recent_runs(store, project_id, limit):
    where, args = (" WHERE t.project_id=?", (project_id,)) if project_id else ("", ())
    return await store.fetch_all(
        "SELECT r.*, t.name AS task_name, t.project_id FROM automation_runs r JOIN automation_tasks t ON r.task_id=t.id"
        + where + " ORDER BY r.created_at DESC LIMIT ?", (*args, max(0, min(limit, 50))),
    )


async def due(store, when):
    return await store.fetch_all("SELECT * FROM automation_tasks WHERE enabled=1 AND next_run_at<=?", (when,))


async def advance(store, row, *, enabled, next_run):
    """只领取读取时的那一次调度。若已被禁用、重设或已被其它 tick 领取，不派发。"""
    return await store.update("automation_tasks", {"enabled": enabled, "next_run_at": next_run, "updated_at": now_iso()},
                              "id=? AND enabled=1 AND next_run_at=? AND updated_at=?",
                              (row["id"], row["next_run_at"], row["updated_at"]))


async def start_run(store, task_id, run_id, trigger, timestamp):
    async with store.transaction() as conn:
        await conn.execute(
            "INSERT INTO automation_runs(id,task_id,status,triggered_by,started_at,created_at) VALUES(?,?,'running',?,?,?)",
            (run_id, task_id, trigger, timestamp, timestamp),
        )
        await conn.execute("UPDATE automation_tasks SET last_run_status='running' WHERE id=?", (task_id,))


async def finish_run(store, task_id, run_id, status, finished, elapsed, result, error):
    async with store.transaction() as conn:
        await conn.execute(
            "UPDATE automation_runs SET status=?,finished_at=?,duration_ms=?,result_msg=?,error_msg=? WHERE id=? AND task_id=?",
            (status, finished, elapsed, result, error, run_id, task_id),
        )
        await conn.execute("UPDATE automation_tasks SET last_run_at=?,last_run_status=?,updated_at=? WHERE id=?",
                           (finished, status, finished, task_id))
