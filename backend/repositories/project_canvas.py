"""画布只取指定项目的摘要；历史工单必须显式选择。"""
import asyncio


async def overview(store, pid, history):
    project = await store.fetch_one("SELECT id,name,git_repo_path FROM projects WHERE id=?", (pid,))
    if not project:
        return None
    reqs, tickets, assets = await asyncio.gather(
        store.fetch_all("SELECT id,title,status,description FROM requirements WHERE project_id=? ORDER BY created_at,id", (pid,)),
        store.fetch_all("""SELECT t.id,t.title,t.status,t.requirement_id,t.parent_ticket_id,t.dependencies
                     FROM tickets t
                     WHERE t.project_id=? AND (? OR t.status!='trashed')
                     ORDER BY t.sort_order,t.created_at,t.id""", (pid, int(history))),
        store.fetch_all("""SELECT a.ticket_id,a.id,a.name,a.path,length(a.content)>0 AS has_content
                     FROM artifacts a JOIN tickets t ON t.id=a.ticket_id AND t.project_id=a.project_id
                     WHERE a.project_id=? AND (? OR t.status!='trashed')
                     ORDER BY a.created_at,a.id""", (pid, int(history))))
    by_ticket = {}
    for asset in assets:
        by_ticket.setdefault(asset.pop("ticket_id"), []).append(asset)
    for row in tickets:
        row["preview_items"] = by_ticket.get(row["id"], [])
        row["artifact_count"] = len(row["preview_items"])
    return {"project": project, "requirements": reqs, "tickets": tickets}


async def ticket(store, pid, tid, history):
    return await store.fetch_one("""SELECT id,project_id,requirement_id,title,status,openspec_stage FROM tickets
        WHERE project_id=? AND id=? AND (? OR status!='trashed')""", (pid, tid, int(history)))


async def outputs(store, pid, tid):
    return await store.fetch_all("""SELECT id,name,kind,type,produced_by,path,created_at,metadata,
        length(content)>0 AS has_content FROM artifacts WHERE project_id=? AND ticket_id=?
        ORDER BY created_at,id""", (pid, tid))


async def jobs(store, pid, tid):
    return await store.fetch_all("""SELECT id,kind,provider,engine,status,result_path,
        created_at,finished_at FROM ai_gen_tasks WHERE project_id=? AND ticket_id=?
        ORDER BY created_at,id""", (pid, tid))


async def content(store, pid, tid, aid, history):
    return await store.fetch_one("""SELECT substr(a.content,1,65536) AS content,length(a.content)>65536 AS truncated
        FROM artifacts a JOIN tickets t ON t.id=a.ticket_id AND t.project_id=a.project_id
        WHERE t.project_id=? AND t.id=? AND a.id=? AND (? OR t.status!='trashed')""", (pid,tid,aid,int(history)))
