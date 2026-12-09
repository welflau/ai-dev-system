"""需求提交、分析认领与取消：先同事务写审计，再由调用方发布事件。"""
import json

from utils import generate_id, now_iso


class DraftConflict(ValueError):
    pass


async def _one(conn, sql, params):
    async with conn.execute(sql, params) as cursor:
        return await cursor.fetchone()


async def _audit(conn, fields, agent, action, before, after, message, stamp):
    log = dict(id=generate_id("LOG"), ticket_id=None, requirement_id=fields["id"], agent_type=agent,
               action=action, from_status=before, to_status=after,
               detail=json.dumps({"message": message}, ensure_ascii=False), level="info", created_at=stamp)
    await conn.execute(
        """INSERT INTO ticket_logs(id,project_id,requirement_id,agent_type,action,from_status,to_status,detail,level,created_at)
           VALUES(:id,:project_id,:requirement_id,:agent_type,:action,:from_status,:to_status,:detail,:level,:created_at)""",
        {**log, "project_id": fields["project_id"]})
    return log


async def _source(conn, pid, title, mid, sid):
    if mid:
        row = await _one(conn, "SELECT * FROM chat_messages WHERE project_id=? AND id=?", (pid, mid))
        if not row or (sid and row["session_id"] and sid != row["session_id"]):
            raise DraftConflict("消息不属于当前项目或会话")
    elif sid:
        row = await _one(conn,
            """SELECT * FROM chat_messages WHERE project_id=? AND session_id=? AND action_type IN ('confirm_requirement','requirement_created')
               AND CASE WHEN json_valid(action_data) THEN trim(json_extract(action_data,'$.title')) END=?
               ORDER BY created_at DESC,rowid DESC LIMIT 1""", (pid, sid, title))
    else:
        row = None
    if row and (row["action_type"] == "requirement_created" or (
            row["action_type"] == "confirm_requirement" and row["action_state"] not in (None, "", "pending")
    )):
        raise DraftConflict("需求草稿已处理")
    sid = (row["session_id"] if row else None) or sid
    if sid:
        owner = await _one(conn, "SELECT project_id FROM chat_sessions WHERE id=?", (sid,))
        if owner and owner["project_id"] != pid and not (sid == "default" and row and row["session_id"] == sid):
            raise DraftConflict("来源会话不属于当前项目")
        if not owner and not row:
            sid = None
    return row, sid


async def submit(store, data, *, agent, message, card=None, message_id=None, session_id=None, material_ids=()):
    """card 仅用于聊天创建；表单没有来源，也不消费同标题卡片。"""
    pid, rid, stamp = data["project_id"], data["id"], data["created_at"]
    async with store.transaction() as conn:
        row, sid = (await _source(conn, pid, data["title"], message_id, session_id)) if card else (None, None)
        fields = {**data, "source_message_id": row["id"] if row else None, "source_session_id": sid}
        if card and material_ids:
            from materials.registry import requirement_links_in_transaction
            fields["description"] += await requirement_links_in_transaction(conn, pid, sid or session_id, material_ids, rid, stamp)
        await conn.execute(
            """INSERT INTO requirements(id,project_id,title,description,priority,status,submitter,module,tags,use_aigc,
                       created_at,updated_at,source_message_id,source_session_id)
               VALUES(:id,:project_id,:title,:description,:priority,:status,:submitter,:module,:tags,:use_aigc,
                       :created_at,:updated_at,:source_message_id,:source_session_id)""", fields)
        log = await _audit(conn, fields, agent, "create", None, fields["status"], message, stamp)
        if card and row and row["action_type"] == "confirm_requirement":
            await conn.execute(
                """UPDATE chat_messages SET action_type='requirement_created',action_state='executed',
                   action_data=?,action_result=? WHERE project_id=? AND id=?""",
                (json.dumps({**card, "description": fields["description"]}, ensure_ascii=False),
                 json.dumps({"requirement_id": rid, "title": data["title"], "at": stamp}, ensure_ascii=False), pid, row["id"]))
    return log, fields["description"]


async def transition(store, pid, rid, *, cancel=False, automatic=False):
    """返回当前状态及本次产生的日志；已分析/不可分析不重复派单。"""
    async with store.transaction() as conn:
        row = await _one(conn, "SELECT id,title,status,project_id FROM requirements WHERE project_id=? AND id=?", (pid, rid))
        if row is None:
            return None, None
        before = row["status"]
        if (cancel and before in {"completed", "cancelled"}) or (not cancel and before != "submitted"):
            return dict(row), None
        target = "cancelled" if cancel else "analyzing"
        stamp = now_iso()
        await conn.execute("UPDATE requirements SET status=?,updated_at=? WHERE project_id=? AND id=? AND status=?",
                           (target, stamp, pid, rid, before))
        log = await _audit(conn, row, None if cancel else "ProductAgent", "update_status" if cancel else "start",
                           before, target, "需求已取消" if cancel else "ProductAgent 开始分析需求" + ("（自动触发）" if automatic else ""), stamp)
        return {**dict(row), "status": target}, log
