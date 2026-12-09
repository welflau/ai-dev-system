"""级联打回在一个快照上查找依赖、更新状态并记录各工单的审计。"""
from collections import defaultdict, deque
from functools import partial
import json

from repositories.ticket_state import record_in_transaction

_GRAPH = "SELECT id, title, status, dependencies, active_run_id FROM tickets WHERE project_id=? AND status!='trashed'"


def _downstream(rows, root_id):
    children = defaultdict(list)
    for row in rows:
        try:
            parents = json.loads(row["dependencies"] or "[]")
        except (ValueError, TypeError):
            continue
        if isinstance(parents, list):
            for parent in parents:
                if isinstance(parent, str):
                    children[parent].append(row)
    result, seen, queue = [], {root_id}, deque([root_id])
    while queue:
        for child in children[queue.popleft()]:
            tid = child["id"]
            if tid not in seen:
                result.append(child)
                seen.add(tid)
                queue.append(tid)
    return result


async def downstream(store, pid, root_id):
    return _downstream(await store.fetch_all(_GRAPH, (pid,)), root_id)


async def _release(conn, timestamp, *, tid):
    await conn.execute("UPDATE tickets SET current_owner=NULL, assigned_agent=NULL WHERE id=?", (tid,))


async def reject(store, root, *, target, agent, message, cascade, downstream_message):
    tid, pid = root["id"], root["project_id"]
    async with store.transaction() as conn:
        root_log = await record_in_transaction(conn, project_id=pid, ticket_id=tid, expected=root["status"], target=target,
                                               expected_run=root.get("active_run_id"), agent=agent, action="reject",
                                               detail={"message": message})
        if root_log is None:
            return None
        logs = [root_log]
        if cascade:
            async with conn.execute(_GRAPH, (pid,)) as cursor:
                rows = [dict(row) for row in await cursor.fetchall()]
            for row in _downstream(rows, tid):
                if row["status"] in ("deployed", "testing_done", "done", "completed"):
                    log = await record_in_transaction(
                        conn, project_id=pid, ticket_id=row["id"], expected=row["status"], target="pending",
                        expected_run=row["active_run_id"], agent="ProductAgent", action="reject",
                        detail={"message": downstream_message}, write_related=partial(_release, tid=row["id"]),
                    )
                    if log:
                        logs.append(log)
    return logs
