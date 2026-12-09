"""把新子单、父单的等待状态与派发日志一次提交。"""
from dataclasses import dataclass

from contracts import WAITING_SUBTASKS_STATUS
from repositories.ticket_state import transition


@dataclass(frozen=True)
class SubtaskDraft:
    id: str
    title: str
    description: str
    start_status: str
    priority: int


async def dispatch(store, *, parent: dict, drafts: list[SubtaskDraft], agent: str, action: str, detail: dict) -> bool:
    if not drafts:
        raise ValueError("至少需要一张子工单")

    async def create_children(conn, timestamp):
        await conn.executemany(
            """INSERT INTO tickets
               (id, project_id, requirement_id, parent_ticket_id, title, description, type,
                module, priority, sort_order, status, assigned_agent, result, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, 'subtask', ?, ?, 0, ?, NULL, NULL, ?, ?)""",
            [(d.id, parent["project_id"], parent["requirement_id"], parent["id"], "[子任务] " + d.title,
              d.description, parent.get("module") or "other", d.priority, d.start_status, timestamp, timestamp)
             for d in drafts],
        )

    return await transition(store, project_id=parent["project_id"], ticket_id=parent["id"],
                            expected=parent["status"], target=WAITING_SUBTASKS_STATUS, action=action,
                            agent=agent, detail=detail, write_related=create_children)


async def for_ticket(store, ticket_id):
    return await store.fetch_all("SELECT * FROM subtasks WHERE ticket_id=? ORDER BY sort_order, created_at", (ticket_id,))


async def update_status(store, ticket_id, subtask_id, status, stamp):
    cur = await store.execute(
        """UPDATE subtasks SET updated_at=?,status=COALESCE(NULLIF(?,''),status),
               completed_at=CASE WHEN ?='completed' THEN ? ELSE completed_at END WHERE id=? AND ticket_id=?""",
        (stamp, status, status, stamp, subtask_id, ticket_id),
    )
    return cur.rowcount == 1


async def add(store, fields):
    return await store.insert("subtasks", fields)
