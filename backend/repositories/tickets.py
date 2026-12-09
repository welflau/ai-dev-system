"""工单读接口。项目 API 用带项目范围的查询；内部编排可按全局工单 ID 读取。"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from database import Database


async def get_for_project(store: Database, *, ticket_id: str, project_id: str) -> dict | None:
    return await store.fetch_one(
        "SELECT * FROM tickets WHERE id = ? AND project_id = ? AND status!='trashed'", (ticket_id, project_id),
    )


async def get_by_id(store: Database, ticket_id: str) -> dict | None:
    return await store.fetch_one("SELECT * FROM tickets WHERE id = ? AND status!='trashed'", (ticket_id,))


async def media_context(store, ticket_id):
    return await store.fetch_one("SELECT project_id, requirement_id, result FROM tickets WHERE id = ?", (ticket_id,))


async def list_for_requirement(store: Database, requirement_id: str) -> list[dict]:
    return await store.fetch_all(
        "SELECT * FROM tickets WHERE requirement_id = ? AND status!='trashed' ORDER BY sort_order, created_at", (requirement_id,),
    )


async def count_by_status(store: Database, project_id: str) -> list[dict]:
    return await store.fetch_all(
        "SELECT status, COUNT(*) AS count FROM tickets WHERE project_id = ? AND status!='trashed' GROUP BY status", (project_id,),
    )


async def list_with_counts(store, project_id, *, status=None, module=None, requirement_id=None):
    conditions, params = ["project_id = ?", "status!='trashed'"], [project_id]
    for column, value in (("status", status), ("module", module), ("requirement_id", requirement_id)):
        if value:
            conditions.append(column + " = ?")
            params.append(value)
    return await store.fetch_all(
        f"""WITH visible AS (SELECT * FROM tickets WHERE {' AND '.join(conditions)}),
            steps AS (SELECT ticket_id, COUNT(*) AS n FROM subtasks
                      WHERE ticket_id IN (SELECT id FROM visible) GROUP BY ticket_id),
            children AS (SELECT parent_ticket_id, COUNT(*) AS n FROM tickets
                         WHERE status!='trashed' AND parent_ticket_id IN (SELECT id FROM visible) GROUP BY parent_ticket_id)
            SELECT v.*, COALESCE(s.n,0) AS subtask_count, COALESCE(c.n,0) AS child_ticket_count
            FROM visible v LEFT JOIN steps s ON s.ticket_id=v.id LEFT JOIN children c ON c.parent_ticket_id=v.id
            ORDER BY v.priority, v.sort_order, v.created_at""", tuple(params),
    )


async def board_rows(store, project_id, requirement_id=None):
    sql = """SELECT t.*, CASE WHEN t.openspec_stage IS NOT NULL THEN
                (SELECT l.action FROM ticket_logs l WHERE l.ticket_id=t.id AND l.project_id=t.project_id
                 AND l.action GLOB 'openspec_*' AND l.action!='openspec_artifact'
                 ORDER BY l.created_at DESC,l.rowid DESC LIMIT 1)
             END AS openspec_action FROM tickets t WHERE t.project_id=? AND t.status!='trashed'"""
    params = [project_id]
    if requirement_id:
        sql += " AND requirement_id=?"
        params.append(requirement_id)
    return await store.fetch_all(sql + " ORDER BY priority, sort_order", tuple(params))


async def count_by_module(store, project_id):
    return await store.fetch_all("SELECT module, COUNT(*) AS count FROM tickets WHERE project_id=? AND status!='trashed' GROUP BY module", (project_id,))


async def children(store, ticket_id):
    return await store.fetch_all("SELECT * FROM tickets WHERE parent_ticket_id=? AND status!='trashed' ORDER BY sort_order, created_at", (ticket_id,))


async def identity_for_project(store, ticket_id, project_id):
    return await store.fetch_one("SELECT id FROM tickets WHERE id=? AND project_id=? AND status!='trashed'", (ticket_id, project_id))


async def record_first_start(conn, timestamp, *, ticket_id):
    await conn.execute("UPDATE tickets SET started_at=COALESCE(NULLIF(started_at, ''), ?) WHERE id=?",
                       (timestamp, ticket_id))


async def record_completion(conn, timestamp, *, ticket_id):
    await conn.execute("UPDATE tickets SET completed_at=? WHERE id=?", (timestamp, ticket_id))


async def clear_action(conn, timestamp, *, ticket_id):
    await conn.execute("UPDATE tickets SET current_action=NULL, current_action_latest_log=NULL, active_run_id=NULL WHERE id=?", (ticket_id,))


async def active_for_stop(store, project_id, stoppable):
    marks = ",".join("?" for _ in stoppable)
    return await store.fetch_all(
        f"SELECT id, status, project_id, requirement_id, active_run_id FROM tickets WHERE project_id=? "
        f"AND (status IN ({marks}) OR substr(status,-12)='_in_progress')", (project_id, *stoppable),
    )


async def matches_execution(store, project_id, ticket_id, status, run_id):
    return bool(await store.fetch_one("SELECT id FROM tickets WHERE project_id=? AND id=? AND status=? AND active_run_id IS ?",
                                      (project_id,ticket_id,status,run_id)))


async def graph_rows(store, project_id, requirement_id=None):
    sql = ("SELECT id,title,status,type,module,priority,assigned_agent,parent_ticket_id,estimated_hours,dependencies "
           "FROM tickets WHERE project_id=? AND status!='trashed'")
    params = (project_id,)
    if requirement_id:
        sql += " AND requirement_id=?"
        params += (requirement_id,)
    return await store.fetch_all(sql + " ORDER BY sort_order, created_at", params)


async def current_action(store, project_id, ticket_id):
    return await store.fetch_one(
        "SELECT id,current_action,current_action_started_at,current_action_latest_log,current_action_updated_at "
        "FROM tickets WHERE project_id=? AND id=?", (project_id, ticket_id),
    )


async def current_actions(store, project_id, ids):
    ids = list(dict.fromkeys(ids))
    rows = []
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        marks = ",".join("?" for _ in batch)
        rows.extend(await store.fetch_all(
            f"SELECT id,current_action FROM tickets WHERE project_id=? AND id IN ({marks}) AND current_action IS NOT NULL",
            (project_id, *batch),
        ))
    return rows


async def edit_basics(store, project_id, ticket_id, fields, stamp):
    # 明确列白名单；普通信息编辑不能改写状态或派单令牌。
    cols = ("title","description","priority","module","estimated_hours","estimated_completion","use_aigc")
    if not any(fields.get(k) is not None for k in cols):
        return False
    cur = await store.execute(
        """UPDATE tickets SET title=COALESCE(?,title),description=COALESCE(?,description),
               priority=COALESCE(?,priority),module=COALESCE(?,module),estimated_hours=COALESCE(?,estimated_hours),
               estimated_completion=COALESCE(?,estimated_completion),use_aigc=COALESCE(?,use_aigc),updated_at=?
           WHERE project_id=? AND id=? AND status!='trashed'""",
        (*(fields.get(k) for k in cols), stamp, project_id, ticket_id),
    )
    return cur.rowcount == 1


async def pending_for_dispatch(store, actionable, processing):
    states, busy = tuple(actionable), tuple(processing)
    if not states:
        return []
    where = "status!='trashed' AND status IN (" + ",".join("?" for _ in states) + ")"
    if busy:
        where += " AND id NOT IN (" + ",".join("?" for _ in busy) + ")"
    return await store.fetch_all("SELECT id,title,status FROM tickets WHERE " + where + " ORDER BY priority,sort_order LIMIT 20",
                                 states + busy)


async def status_row(store, ticket_id):
    return await store.fetch_one(
        'SELECT status FROM tickets WHERE id = ?',
        (ticket_id,),
    )


async def increment_change_count(store, timestamp, ticket_id):
    return await store.execute(
        'UPDATE tickets SET change_count = COALESCE(change_count, 0) + 1, updated_at = ? WHERE id = ?',
        (timestamp, ticket_id),
    )


async def propose_change(store, timestamp, ticket_id):
    return await store.execute(
        "UPDATE tickets SET change_count=COALESCE(change_count,0)+1, openspec_stage='proposed', "
        'updated_at=? WHERE id=?',
        (timestamp, ticket_id),
    )


async def title_row(store, ticket_id):
    return await store.fetch_one(
        'SELECT title FROM tickets WHERE id = ?',
        (ticket_id,),
    )


async def child_progress(store, parent_id):
    return await store.fetch_all(
        "SELECT id, title, status FROM tickets WHERE parent_ticket_id = ? AND status!='trashed'",
        (parent_id,),
    )


async def project_and_type(store, ticket_id):
    return await store.fetch_one(
        'SELECT project_id, type FROM tickets WHERE id = ?',
        (ticket_id,),
    )


async def active_requirement_statuses(store, requirement_id):
    return await store.fetch_all(
        "SELECT status FROM tickets WHERE requirement_id = ? AND status NOT IN ('cancelled','trashed')",
        (requirement_id,),
    )


async def pending_with_dependencies(store, project_id, status):
    return await store.fetch_all(
        'SELECT * FROM tickets WHERE project_id = ? AND status = ? AND dependencies IS NOT NULL AND '
        "dependencies != '[]'",
        (project_id, status),
    )


async def types_for_project(store, project_id):
    return await store.fetch_all(
        'SELECT DISTINCT type FROM tickets WHERE project_id = ?',
        (project_id,),
    )


async def dependency_summary(store, ticket_id):
    return await store.fetch_one(
        'SELECT id, title, status FROM tickets WHERE id = ?',
        (ticket_id,),
    )


async def brief(store, ticket_id):
    return await store.fetch_one(
        'SELECT title, description FROM tickets WHERE id = ?',
        (ticket_id,),
    )


async def poll_candidates(db, all_statuses):
    if all_statuses:
        placeholders = ",".join(["?"] * len(all_statuses))
        where = (
            f"t.status IN ({placeholders}) "
            f"OR t.status GLOB '*_in_progress' "
            f"OR t.status = 'deploying'"
        )
        params = tuple(all_statuses)
    else:
        where = "t.status GLOB '*_in_progress' OR t.status = 'deploying'"
        params = ()
    sql = f"""
            SELECT t.*, r.status as req_status
            FROM tickets t
            LEFT JOIN requirements r ON t.requirement_id = r.id
            WHERE ({where}) AND t.status!='trashed'
            ORDER BY t.priority ASC, t.sort_order ASC
        """
    return await db.fetch_all(sql, params)


async def begin_action(store, current_action, current_action_started_at, *, ticket_id):
    return await store.update("tickets", {
        "current_action": current_action,
        "current_action_started_at": current_action_started_at,
        "current_action_latest_log": None,
        "current_action_updated_at": current_action_started_at,
        "updated_at": current_action_started_at,
    }, "id = ?", (ticket_id,))


async def clear_action_progress(store, *, ticket_id):
    return await store.update("tickets", {
        "current_action": None,
        "current_action_started_at": None,
        "current_action_latest_log": None,
        "current_action_updated_at": None,
    }, "id = ?", (ticket_id,))


async def record_action_log(store, current_action_latest_log, current_action_updated_at, *, ticket_id):
    return await store.update("tickets", {
        "current_action_latest_log": current_action_latest_log,
        "current_action_updated_at": current_action_updated_at,
        "updated_at": current_action_updated_at,
    }, "id = ?", (ticket_id,))


async def record_diagnosis(store, diagnosis, updated_at, *, ticket_id):
    return await store.update("tickets", {"diagnosis": diagnosis, "updated_at": updated_at}, "id = ?", (ticket_id,))


async def add(store, fields):
    return await store.insert("tickets", fields)


async def touch(store, updated_at, *, ticket_id):
    return await store.update("tickets", {"updated_at": updated_at}, "id = ?", (ticket_id,))


async def set_dependencies(store, dependencies, updated_at, *, ticket_id):
    return await store.update("tickets", {"dependencies": dependencies, "updated_at": updated_at}, "id = ?", (ticket_id,))
