"""直接建单的项目需求桶、来源草稿、工单与创建日志。"""
import json

from utils import generate_id, now_iso

BUCKET_TITLE = "独立工单"


class DraftAlreadyHandled(Exception):
    pass


async def _bucket(conn, pid, stamp):
    async with conn.execute("SELECT id FROM requirements WHERE project_id=? AND status='standalone' ORDER BY rowid LIMIT 1",
                            (pid,)) as cursor:
        row = await cursor.fetchone()
    if row:
        return row["id"]
    rid = generate_id("REQ")
    await conn.execute(
        "INSERT INTO requirements(id,project_id,title,description,status,priority,created_at,updated_at) "
        "VALUES(?,?,?,?,'standalone','medium',?,?)",
        (rid, pid, BUCKET_TITLE, "项目独立工单集合，由用户直接创建，不经过需求拆单流程。", stamp, stamp),
    )
    return rid


async def ensure_bucket(store, pid):
    async with store.transaction() as conn:
        return await _bucket(conn, pid, now_iso())


async def _source(conn, pid, tid, title, message_id, session_id, stamp):
    if message_id:
        async with conn.execute("SELECT id,session_id,action_type,action_state FROM chat_messages WHERE id=? AND project_id=?",
                                (message_id, pid)) as cur:
            row = await cur.fetchone()
        if not row:
            return None
        if row["action_type"] != "confirm_direct_ticket":
            return row["id"], row["session_id"]
        if row["action_state"] not in (None, "", "pending"):
            raise DraftAlreadyHandled
    else:
        async with conn.execute(
            """SELECT id,session_id FROM chat_messages WHERE project_id=? AND action_type='confirm_direct_ticket'
               AND COALESCE(action_state,'') IN ('','pending') AND (? IS NULL OR session_id=?)
               AND CASE WHEN json_valid(action_data) THEN trim(json_extract(action_data,'$.title')) END=?
               ORDER BY created_at DESC, rowid DESC LIMIT 1""", (pid, session_id, session_id, title.strip()),
        ) as cur:
            row = await cur.fetchone()
        if not row:
            return None
        message_id = row["id"]
    detail = json.dumps({"ticket_id": tid, "title": title, "at": stamp}, ensure_ascii=False)
    await conn.execute("UPDATE chat_messages SET action_state='executed',action_result=? WHERE id=? AND project_id=?",
                       (detail, message_id, pid))
    return message_id, row["session_id"]


async def create(store, pid, fields, title, message_id, session_id):
    async with store.transaction() as conn:
        tid, stamp = fields["id"], fields["created_at"]
        rid = await _bucket(conn, pid, stamp)
        source = await _source(conn, pid, tid, title, message_id, session_id, stamp)
        candidate = (source[1] if source else None) or session_id
        session = None
        if candidate and (source or not message_id):
            # 旧项目消息可能没有对应的 chat_sessions 行；有会话行时以它的归属为准。
            async with conn.execute("SELECT project_id FROM chat_sessions WHERE id=?", (candidate,)) as cur:
                owner = await cur.fetchone()
            if (owner and owner["project_id"] == pid) or (not owner and source and source[1] == candidate):
                session = candidate
        await conn.execute(
            """INSERT INTO tickets(id,requirement_id,project_id,title,description,type,module,priority,status,estimated_hours,
                       use_aigc,created_at,updated_at,source_message_id,source_session_id)
               VALUES(:id,:rid,:pid,:title,:description,:type,:module,:priority,:status,:estimated_hours,
                      :use_aigc,:created_at,:created_at,:source,:session)""",
            {**fields, "rid": rid, "pid": pid, "source": source[0] if source else None, "session": session},
        )
        await conn.execute(
            """INSERT INTO ticket_logs(id,ticket_id,requirement_id,project_id,agent_type,action,detail,level,created_at)
               VALUES(?,?,?,?,'Operator','create',?,'info',?)""",
            (generate_id("LOG"), tid, rid, pid, json.dumps({"message": f"直接创建工单：{title[:60]}"}, ensure_ascii=False), stamp),
        )
    return rid


async def source_message(store, project_id, ticket):
    mid = ticket.get("source_message_id")
    if not mid:
        return None
    row = await store.fetch_one(
        """SELECT m.id,m.content,m.created_at,
               CASE WHEN s.project_id=? OR (s.id IS NULL AND m.session_id IS NOT NULL)
                    THEN COALESCE(m.session_id,?) END AS session_id
           FROM chat_messages m LEFT JOIN chat_sessions s ON s.id=COALESCE(m.session_id,?)
           WHERE m.id=? AND m.project_id=?""",
        (project_id, ticket.get("source_session_id"), ticket.get("source_session_id"), mid, project_id),
    )
    if row:
        return {"message_id": mid, "session_id": row["session_id"], "created_at": row["created_at"],
                "snippet": (row["content"] or "")[:120].replace("\n", " ")}
    return None
