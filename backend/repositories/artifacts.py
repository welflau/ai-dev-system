"""工单产物读写。阶段产物使用当前事务，读取时按最近的优先。"""
from dataclasses import dataclass

from utils import generate_id


@dataclass(frozen=True)
class StageArtifact:
    kind: str
    name: str
    content: str | None
    metadata: str | None = None
    path: str | None = None


async def save_stage_result(conn, timestamp, *, ticket_id, result_json, artifact: StageArtifact | None,
                            additional_artifacts=(), completed=False, diagnosis=None):
    """由状态仓储验证项目、状态和批次后调用；从同一工单取归属。"""
    await conn.execute("UPDATE tickets SET result=COALESCE(?,result), active_run_id=NULL WHERE id=?", (result_json, ticket_id))
    if diagnosis is not None:
        await conn.execute("UPDATE tickets SET diagnosis=? WHERE id=?", (diagnosis, ticket_id))
    if completed:
        await conn.execute("UPDATE tickets SET completed_at=? WHERE id=?", (timestamp, ticket_id))
    for item in ((artifact,) if artifact else ()) + tuple(additional_artifacts):
        await conn.execute(
            """INSERT INTO artifacts(id, project_id, requirement_id, ticket_id, type, name, content, metadata, path, created_at)
               SELECT ?, project_id, requirement_id, id, ?, ?, ?, ?, ?, ? FROM tickets WHERE id=?""",
            (generate_id("ART"), item.kind, item.name, item.content, item.metadata, item.path, timestamp, ticket_id),
        )


async def media_for_ticket(store, ticket_id):
    return await store.fetch_all(
        "SELECT type, path, content FROM artifacts WHERE ticket_id = ? ORDER BY created_at DESC", (ticket_id,),
    )


async def for_ticket(store, ticket_id):
    return await store.fetch_all(
        "SELECT * FROM artifacts WHERE ticket_id = ? ORDER BY created_at DESC", (ticket_id,),
    )


async def for_requirement(store, requirement_id):
    return await store.fetch_all(
        "SELECT a.*, t.title as ticket_title FROM artifacts a LEFT JOIN tickets t ON a.ticket_id = t.id WHERE a.requirement_id = ? ORDER BY a.created_at DESC", (requirement_id,),
    )


async def recent_for_chat(store, project_id):
    return await store.fetch_all(
        "SELECT type,name,path,created_at FROM artifacts WHERE project_id=? "
        "ORDER BY created_at DESC LIMIT 20", (project_id,))


async def revert_evidence(store, pid, tid):
    return await store.fetch_all("SELECT path,metadata,type FROM artifacts WHERE project_id=? AND ticket_id=?", (pid,tid))


async def recent_paths(store, ticket_id):
    return await store.fetch_all(
        'SELECT path FROM artifacts WHERE ticket_id = ? ORDER BY created_at DESC LIMIT 20',
        (ticket_id,),
    )


async def chronological_for_ticket(store, ticket_id):
    return await store.fetch_all(
        'SELECT * FROM artifacts WHERE ticket_id = ? ORDER BY created_at',
        (ticket_id,),
    )


async def chronological_for_requirement(store, requirement_id):
    return await store.fetch_all(
        'SELECT * FROM artifacts WHERE requirement_id = ? ORDER BY created_at',
        (requirement_id,),
    )


async def add(store, fields):
    return await store.insert("artifacts", fields)
