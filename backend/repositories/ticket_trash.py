"""可撤销地从日常视图和调度中移除工单；保留行、日志和作品文件。"""
import json

from repositories.ticket_state import record_in_transaction


class TrashConflict(ValueError):
    pass


_RESTING = {"pending", "todo", "blocked", "cancelled", "done", "completed", "deployed", "testing_done"}
_SNAPSHOT = """WITH jobs AS (
    SELECT ticket_id, MAX(CASE WHEN status IN ('waiting','queued','pending','running') THEN id END) AS live_job,
           MAX(status='tracking_lost') AS tracking_lost FROM ai_gen_tasks
    WHERE project_id=? GROUP BY ticket_id)
    SELECT t.id,t.title,t.status,t.parent_ticket_id,t.dependencies,t.active_run_id,t.current_action,
           jobs.live_job, jobs.tracking_lost FROM tickets t LEFT JOIN jobs ON jobs.ticket_id=t.id
    WHERE t.project_id=? ORDER BY t.sort_order,t.created_at"""


async def list_items(store, pid, *, candidates=False):
    if candidates:
        rows = await store.fetch_all(_SNAPSHOT, (pid, pid))
        links = _selection_links(rows)
        return [dict(id=r["id"], title=r["title"], status=r["status"], requires=sorted(links[r["id"]]),
                     blocked_reason=_blocker(r), tracking_lost=bool(r["tracking_lost"]))
                for r in rows if r["status"] != "trashed"]
    return await store.fetch_all(
        """SELECT t.id,t.title,t.updated_at,
             (SELECT from_status FROM ticket_logs WHERE ticket_id=t.id AND project_id=t.project_id
              AND action='ticket_trashed' ORDER BY rowid DESC LIMIT 1) AS previous_status
           FROM tickets t WHERE project_id=? AND status='trashed' ORDER BY updated_at DESC,t.id""", (pid,))


def _parents(row):
    try:
        deps = json.loads(row["dependencies"] or "[]")
    except (TypeError, ValueError):
        deps = None
    if not isinstance(deps, list) or not all(isinstance(k, str) for k in deps):
        raise TrashConflict(f"请先核对「{row['title']}」的依赖记录。")
    return set(deps) | ({row["parent_ticket_id"]} if row["parent_ticket_id"] else set())


def _blocker(row):
    if row["status"] not in _RESTING or row["active_run_id"] or row["current_action"]:
        return "工单未处于空闲状态，请先停止执行。"
    if row["live_job"]:
        return f"生成任务 {row['live_job']} 尚未结束，请在任务结束后重新打开。"
    return ""


def _selection_links(rows):
    visible = {r["id"]: r for r in rows if r["status"] != "trashed"}
    links = {k: set() for k in visible}
    for k, r in visible.items():
        for parent in _parents(r):
            if parent in visible:
                links[parent].add(k)
        parent = visible.get(r["parent_ticket_id"])
        if parent and parent["status"] == "waiting_subtasks":
            links[k].add(parent["id"])
    return links


async def move(store, pid, ids, *, restore=False):
    selected = set(ids)
    logs = []
    async with store.transaction() as conn:
        async with conn.execute(_SNAPSHOT, (pid, pid)) as cur:
            rows = {r["id"]: r for r in await cur.fetchall()}
        if not selected.issubset(rows):
            raise TrashConflict("部分工单不属于当前项目或已不存在，请刷新。")
        if restore:
            if any(rows[k]["status"] != "trashed" for k in ids):
                raise TrashConflict("部分工单已不在回收站。")
            needed = set().union(*(_parents(rows[k]) for k in ids)) - selected
            blocked = [r for k, r in rows.items() if k in needed and r["status"] == "trashed"]
            if blocked:
                raise TrashConflict("请一并恢复前置或父工单：" + "、".join(r["title"] for r in blocked))
        else:
            for k in ids:
                r = rows[k]
                reason = _blocker(r)
                if reason:
                    raise TrashConflict(f"「{r['title']}」：{reason}")
            links = _selection_links(rows.values())
            missing = set().union(*(links[k] for k in ids)) - selected
            affected = [r for k, r in rows.items() if k in missing]
            if affected:
                raise TrashConflict("仍有关联工单未选择，请先调整依赖或一并选择：" +
                                    "、".join(f"{r['title']} (#{r['id'][-6:]})" for r in affected))
        for k in ids:
            target = "trashed"
            if restore:
                async with conn.execute(
                    "SELECT from_status FROM ticket_logs WHERE ticket_id=? AND project_id=? AND action='ticket_trashed' "
                    "ORDER BY rowid DESC LIMIT 1", (k, pid)) as cur:
                    prev = await cur.fetchone()
                if not prev or prev[0] not in _RESTING:
                    raise TrashConflict("找不到有效的删除前状态，没有恢复任何工单。")
                target = prev[0]
            log = await record_in_transaction(conn, project_id=pid, ticket_id=k, expected=rows[k]["status"],
                                             target=target, agent="Operator",
                                             action="ticket_trash_restored" if restore else "ticket_trashed",
                                             detail={"message": "从回收站恢复" if restore else "移入回收站"})
            if not log:
                raise TrashConflict("工单状态已变化，请刷新。")
            logs.append(log)
    return logs
