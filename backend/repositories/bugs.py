"""BUG 读写均绑定项目；手动和轮询派工争用同一个 open 状态。"""
from utils import now_iso


async def for_project(store, project_id, status=None):
    where, args = (" AND status=?", (status,)) if status else ("", ())
    return await store.fetch_all("SELECT * FROM bugs WHERE project_id=?" + where + " ORDER BY created_at DESC",
                                 (project_id, *args))


async def get(store, project_id, bug_id):
    return await store.fetch_one("SELECT * FROM bugs WHERE project_id=? AND id=?", (project_id, bug_id))


async def create(store, values):
    async with store.transaction() as conn:
        result = await conn.execute(
            """INSERT INTO bugs(id,project_id,requirement_id,title,description,priority,status,version_id,fix_notes,
                       created_at,updated_at,fixed_at)
               SELECT :id,:project_id,:requirement_id,:title,:description,:priority,:status,:version_id,:fix_notes,
                      :created_at,:updated_at,:fixed_at
               WHERE :requirement_id IS NULL OR EXISTS(SELECT 1 FROM requirements WHERE id=:requirement_id AND project_id=:project_id)""",
            values)
        if not result.rowcount:
            return None
        async with conn.execute("SELECT * FROM bugs WHERE project_id=? AND id=?", (values["project_id"], values["id"])) as cur:
            return dict(await cur.fetchone())


async def update(store, project_id, bug_id, changes):
    if await store.update("bugs", changes, "project_id=? AND id=?", (project_id, bug_id)):
        return await get(store, project_id, bug_id)
    return None


async def delete(store, project_id, bug_id):
    return await store.delete("bugs", "project_id=? AND id=?", (project_id, bug_id))


async def claim_open(store, project_id, bug_id):
    return await store.update("bugs", {"status":"in_dev", "updated_at":now_iso()},
                              "project_id=? AND id=? AND status='open'", (project_id, bug_id))


async def in_development_for_ticket(store, ticket_id, project_id):
    return await store.fetch_all(
        "SELECT id FROM bugs WHERE ticket_id = ? AND project_id = ? AND status = 'in_dev'",
        (ticket_id, project_id),
    )


async def open_by_priority(store):
    return await store.fetch_all(
        """SELECT b.*, p.id as proj_id
               FROM bugs b
               JOIN projects p ON b.project_id = p.id
               WHERE b.status = 'open'
               ORDER BY
                 CASE b.priority WHEN 'critical' THEN 1 WHEN 'high' THEN 2 WHEN 'medium' THEN 3 ELSE 4 END,
                 b.created_at ASC""",
    )


async def linked_ticket_identity(store, bug_id):
    return await store.fetch_one(
        'SELECT id FROM tickets WHERE id = (SELECT ticket_id FROM bugs WHERE id = ?)',
        (bug_id,),
    )


async def title_row(store, bug_id):
    return await store.fetch_one(
        'SELECT title FROM bugs WHERE id = ?',
        (bug_id,),
    )


async def for_ticket(store, ticket_id):
    return await store.fetch_one(
        'SELECT * FROM bugs WHERE ticket_id = ?',
        (ticket_id,),
    )


async def add_compile_issue(store, fields):
    return await store.insert("bugs", fields)


async def complete_version(store, fixed_at, version_id, *, bug_id):
    return await store.update("bugs", {
        "status": 'fixed',
        "fixed_at": fixed_at,
        "version_id": version_id,
        "updated_at": fixed_at,
    }, "id = ?", (bug_id,))


async def complete_compile_fix(store, fixed_at, updated_at, *, bug_id):
    return await store.update("bugs", {
        "status": 'fixed',
        "fix_notes": 'UBT 编译通过，自动标记修复',
        "fixed_at": fixed_at,
        "updated_at": updated_at,
    }, "id = ?", (bug_id,))


async def link_requirement(store, requirement_id, updated_at, *, bug_id):
    return await store.update("bugs", {"requirement_id": requirement_id, "updated_at": updated_at}, "id = ?", (bug_id,))


async def link_ticket(store, ticket_id, updated_at, *, bug_id):
    return await store.update("bugs", {"ticket_id": ticket_id, "updated_at": updated_at}, "id = ?", (bug_id,))


async def set_workflow_status(store, status, updated_at, *, bug_id):
    return await store.update("bugs", {"status": status, "updated_at": updated_at}, "id = ?", (bug_id,))
