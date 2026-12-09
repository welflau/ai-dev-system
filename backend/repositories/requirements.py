"""需求读接口；调用方已使用的字典字段与缺失值保持不变。"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from database import Database


async def get_for_project(store: Database, *, requirement_id: str, project_id: str) -> dict | None:
    return await store.fetch_one(
        "SELECT * FROM requirements WHERE id = ? AND project_id = ?", (requirement_id, project_id),
    )


async def get_by_id(store: Database, requirement_id: str) -> dict | None:
    return await store.fetch_one("SELECT * FROM requirements WHERE id = ?", (requirement_id,))


async def count_by_status(store, project_id):
    return await store.fetch_all("SELECT status, COUNT(*) AS count FROM requirements WHERE project_id=? GROUP BY status", (project_id,))


async def recent_for_chat(store, project_id):
    return await store.fetch_all(
        "SELECT id,title,status,priority,branch_name,created_at FROM requirements WHERE project_id=? "
        "ORDER BY created_at DESC LIMIT 10", (project_id,))


async def count_for_project(store, project_id):
    row = await store.fetch_one("SELECT COUNT(*) AS count FROM requirements WHERE project_id=?", (project_id,))
    return row["count"] if row else 0


async def list_with_ticket_counts(store, project_id, status=None):
    query = """SELECT r.*,COALESCE(t.n,0) AS ticket_count FROM requirements r
               LEFT JOIN (SELECT requirement_id,COUNT(*) AS n FROM tickets WHERE project_id=? AND status!='trashed' GROUP BY requirement_id) t
               ON t.requirement_id=r.id WHERE r.project_id=?"""
    params = [project_id, project_id]
    if status:
        query += " AND r.status=?"
        params.append(status)
    return await store.fetch_all(query + " ORDER BY r.created_at DESC", tuple(params))


async def tickets_with_child_counts(store, project_id, rid):
    return await store.fetch_all(
        """SELECT t.*,COALESCE(c.n,0) AS child_ticket_count FROM tickets t
           LEFT JOIN (SELECT parent_ticket_id,COUNT(*) AS n FROM tickets WHERE project_id=? AND status!='trashed' GROUP BY parent_ticket_id) c
             ON c.parent_ticket_id=t.id WHERE t.project_id=? AND t.requirement_id=? AND t.status!='trashed' ORDER BY t.sort_order,t.created_at""",
        (project_id, project_id, rid))


async def recent_logs(store, project_id, rid):
    return await store.fetch_all(
        "SELECT * FROM ticket_logs WHERE project_id=? AND requirement_id=? ORDER BY created_at DESC LIMIT 50", (project_id, rid))


async def update_for_project(store, project_id, rid, fields):
    await store.update("requirements", fields, "project_id=? AND id=?", (project_id, rid))


async def analyzing(store):
    return await store.fetch_all(
        "SELECT id, project_id, title FROM requirements WHERE status = 'analyzing'",
    )


async def title_row(store, requirement_id):
    return await store.fetch_one(
        'SELECT title FROM requirements WHERE id=?',
        (requirement_id,),
    )


async def branch_row(store, requirement_id):
    return await store.fetch_one(
        'SELECT branch_name FROM requirements WHERE id = ?',
        (requirement_id,),
    )


async def active_statuses(store, project_id):
    return await store.fetch_all(
        "SELECT status FROM requirements WHERE project_id = ? AND status != 'cancelled'",
        (project_id,),
    )


async def aigc_setting(store, requirement_id):
    return await store.fetch_one(
        'SELECT use_aigc FROM requirements WHERE id = ?',
        (requirement_id,),
    )


async def status_row(store, requirement_id):
    return await store.fetch_one(
        'SELECT status FROM requirements WHERE id = ?',
        (requirement_id,),
    )


async def add(store, fields):
    return await store.insert("requirements", fields)


async def complete(store, status, completed_at, updated_at, *, requirement_id):
    return await store.update("requirements", {
        "status": status,
        "completed_at": completed_at,
        "updated_at": updated_at,
    }, "id = ?", (requirement_id,))


async def save_prd(store, prd_content, updated_at, *, requirement_id):
    return await store.update("requirements", {"prd_content": prd_content, "updated_at": updated_at}, "id = ?", (requirement_id,))


async def set_workflow_status(store, status, updated_at, *, requirement_id):
    return await store.update("requirements", {"status": status, "updated_at": updated_at}, "id = ?", (requirement_id,))


async def save_branch(store, branch_name, updated_at, *, requirement_id):
    return await store.update("requirements", {"branch_name": branch_name, "updated_at": updated_at}, "id = ?", (requirement_id,))
