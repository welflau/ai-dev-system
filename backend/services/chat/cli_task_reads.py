"""读取聊天 CLI 任务；数据库存历史记录，进程内的任务提供实时状态和输出。"""
import logging

from database import db

logger = logging.getLogger(__name__)

# 原写入端通过 api.chat._CLI_TASKS 使用同一个字典，进程重启后清空。
live_tasks: dict[str, dict] = {}


def _in_scope(task: dict, owner: str, session: str = "") -> bool:
    return (task.get("project_id") or "") == owner and (not session or task.get("session_key") == session)


def _stored_detail(row: dict) -> dict:
    return {
        "id": row["id"], "type": "cli_task", "title": row["title"], "tool": row["tool"],
        "status": row["status"], "output_lines": (row["output"] or "").splitlines(),
        "created_at": row["created_at"], "duration_ms": row["duration_ms"],
    }


async def read_task_list(owner: str, session: str = "") -> list[dict]:
    sql = ("SELECT id, project_id, title, tool, status, output, duration_ms, created_at, session_key, session_label "
           "FROM cli_task_log WHERE project_id=?")
    params = (owner, session) if session else (owner,)
    if session:
        sql += " AND session_key=?"
    try:
        rows = await db.fetch_all(sql + " ORDER BY created_at DESC LIMIT 100", params)
    except Exception:
        logger.debug("读取 CLI 历史列表失败，回退到内存", exc_info=True)
        eligible = (t for t in live_tasks.values() if _in_scope(t, owner, session))
        return sorted(eligible, key=lambda t: t["created_at"], reverse=True)[:50]

    live = {tid: t for tid, t in live_tasks.items() if _in_scope(t, owner, session)}
    stored = []
    for row in rows:
        item = _stored_detail(row)
        current = live.pop(row["id"], None)
        item.update(project_id=owner, session_key=row["session_key"] or "", session_label=row["session_label"] or "")
        if current:
            item["status"] = current.get("status")
            item["output_lines"] = current.get("output_lines") or item["output_lines"]
            item["duration_ms"] = current.get("duration_ms") or item["duration_ms"]
        elif item["status"] == "running":
            # 沿用面板约定：进程中已无实时任务时，历史 running 在列表中显示为 success。
            item["status"] = "success"
        stored.append(item)
    pending = [{**t, "type": "cli_task"} for t in reversed(live.values())]
    return (pending + stored)[:100]


async def read_task_detail(owner: str, task_id: str) -> dict | None:
    current = live_tasks.get(task_id)
    if current and _in_scope(current, owner):
        return current
    try:
        row = await db.fetch_one(
            "SELECT id, title, tool, status, output, duration_ms, created_at FROM cli_task_log "
            "WHERE id=? AND project_id=?", (task_id, owner),
        )
    except Exception:
        logger.debug("读取 CLI 历史详情失败", exc_info=True)
        return None
    return _stored_detail(row) if row else None
