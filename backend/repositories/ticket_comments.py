"""人工评论与回复目标须属于同一工单。写入成功后调用方才通知或派单。"""
from utils import generate_id, now_iso


class InvalidReply(ValueError):
    pass


async def add(store, ticket_id, content, phase, log_id, parent_id):
    async with store.transaction() as conn:
        async with conn.execute("SELECT project_id FROM tickets WHERE id=?", (ticket_id,)) as cur:
            ticket = await cur.fetchone()
        if not ticket:
            return None
        pid = ticket["project_id"]
        if log_id:
            async with conn.execute("SELECT 1 FROM ticket_logs WHERE id=? AND ticket_id=? AND (project_id=? OR project_id IS NULL)",
                                    (log_id,ticket_id,pid)) as cur:
                if not await cur.fetchone():
                    raise InvalidReply("引用的日志不属于当前工单")
        if parent_id:
            async with conn.execute("SELECT 1 FROM ticket_comments WHERE id=? AND ticket_id=? AND project_id=?",
                                    (parent_id,ticket_id,pid)) as cur:
                if not await cur.fetchone():
                    raise InvalidReply("引用的评论不属于当前工单")
        cid, stamp = "CMT-" + generate_id(), now_iso()
        await conn.execute("""INSERT INTO ticket_comments(id,ticket_id,project_id,author,author_type,content,phase,
                         reply_to_log_id,reply_to_comment_id,created_at) VALUES(?,?,?,'你','human',?,?,?,?,?)""",
                           (cid,ticket_id,pid,content,phase,log_id,parent_id,stamp))
        return cid, stamp, pid


async def delete_human(store, tid, cid):
    async with store.transaction() as conn:
        async with conn.execute("SELECT author_type FROM ticket_comments WHERE id=? AND ticket_id=?", (cid,tid)) as cur:
            row = await cur.fetchone()
        if not row:
            return "missing"
        if row["author_type"] != "human":
            return "forbidden"
        await conn.execute("DELETE FROM ticket_comments WHERE id=? AND ticket_id=? AND author_type='human'", (cid,tid))
        return "deleted"


async def discussion_history(store, ticket_id):
    return await store.fetch_all(
        'SELECT author, author_type, content FROM ticket_comments WHERE ticket_id = ? ORDER BY '
        'created_at ASC',
        (ticket_id,),
    )


async def reply_targets(store, comment_id):
    return await store.fetch_one(
        'SELECT reply_to_log_id, reply_to_comment_id FROM ticket_comments WHERE id = ?',
        (comment_id,),
    )


async def human_history(store, ticket_id):
    return await store.fetch_all(
        'SELECT author, content, created_at FROM ticket_comments WHERE ticket_id = ? AND author_type = '
        "'human' ORDER BY created_at ASC",
        (ticket_id,),
    )


async def add_generated(store, fields):
    return await store.insert("ticket_comments", fields)
