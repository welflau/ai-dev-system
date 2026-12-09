"""里程碑和需求关联。重新生成时在同一事务替换自动规划的部分。"""
from utils import now_iso


async def list_for_project(store, pid):
    return await store.fetch_all(
        """SELECT m.*, COALESCE(r.n,0) AS requirement_count FROM milestones m LEFT JOIN
           (SELECT milestone_id, COUNT(*) AS n FROM requirements WHERE project_id=? GROUP BY milestone_id) r
           ON r.milestone_id=m.id WHERE m.project_id=? ORDER BY m.sort_order,m.created_at""", (pid,pid))


async def get(store, pid, mid):
    return await store.fetch_one("SELECT * FROM milestones WHERE project_id=? AND id=?", (pid,mid))


async def add(store, values):
    await store.insert("milestones", values)


async def update(store, pid, mid, values):
    return await store.update("milestones", values, "project_id=? AND id=?", (pid,mid))


async def remove(store, pid, mid):
    async with store.transaction() as conn:
        async with conn.execute("SELECT 1 FROM milestones WHERE project_id=? AND id=?", (pid,mid)) as cursor:
            if not await cursor.fetchone():
                return False
        await conn.execute("UPDATE requirements SET milestone_id=NULL WHERE project_id=? AND milestone_id=?", (pid,mid))
        await conn.execute("DELETE FROM milestones WHERE project_id=? AND id=?", (pid,mid))
        return True


async def has_milestones(store, pid):
    return bool(await store.fetch_one("SELECT 1 FROM milestones WHERE project_id=? LIMIT 1", (pid,)))


async def save_plan(store, pid, rows, *, replace):
    if not rows:
        return False
    async with store.transaction() as conn:
        if replace:
            await conn.execute("""UPDATE requirements SET milestone_id=NULL WHERE project_id=? AND milestone_id IN
                               (SELECT id FROM milestones WHERE project_id=? AND source='ai_generated')""", (pid,pid))
            await conn.execute("DELETE FROM milestones WHERE project_id=? AND source='ai_generated'", (pid,))
        else:
            async with conn.execute("SELECT 1 FROM milestones WHERE project_id=? LIMIT 1", (pid,)) as cursor:
                if await cursor.fetchone():
                    return False
        await conn.executemany(
            """INSERT INTO milestones(id,project_id,title,description,sort_order,status,planned_start,planned_end,
                    source,progress,created_at,updated_at)
               VALUES(:id,:project_id,:title,:description,:sort_order,'planned',:planned_start,:planned_end,
                    'ai_generated',0,:created_at,:created_at)""", rows)
    return True


async def associate(store, pid, rid, mid):
    return await store.update("requirements", {"milestone_id":mid, "updated_at":now_iso()},
                              "project_id=? AND id=? AND EXISTS(SELECT 1 FROM milestones WHERE id=? AND project_id=?)",
                              (pid,rid,mid,pid))


async def progress_counts(store, pid, mid):
    reqs = await store.fetch_one(
        """SELECT COUNT(*) AS n, COUNT(CASE WHEN status='completed' THEN 1 END) AS done
           FROM requirements WHERE project_id=? AND milestone_id=?""", (pid,mid))
    tickets = await store.fetch_all(
        """SELECT t.status,COUNT(*) AS n FROM tickets t JOIN requirements r ON r.id=t.requirement_id
           WHERE t.project_id=? AND r.project_id=? AND r.milestone_id=? GROUP BY t.status""", (pid,pid,mid))
    return reqs, {r["status"]:r["n"] for r in tickets}


async def active_ids(store, pid):
    rows = await store.fetch_all("SELECT id FROM milestones WHERE project_id=? AND status NOT IN ('completed','cancelled')", (pid,))
    return [r["id"] for r in rows]


async def first_in_progress(store, project_id):
    return await store.fetch_one(
        """SELECT id, title FROM milestones
               WHERE project_id = ? AND status = 'in_progress'
               ORDER BY planned_start ASC LIMIT 1""",
        (project_id,),
    )


async def first_planned(store, project_id):
    return await store.fetch_one(
        """SELECT id, title FROM milestones
               WHERE project_id = ? AND status = 'planned'
               ORDER BY planned_start ASC LIMIT 1""",
        (project_id,),
    )
