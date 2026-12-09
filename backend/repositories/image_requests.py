"""图片请求队列；从聊天卡片确认时，请求和卡片状态一起提交。"""
import json


class CardConflict(ValueError):
    pass


class CardMissing(ValueError):
    pass


async def recent(store, project_id, limit):
    if project_id:
        return await store.fetch_all("SELECT * FROM image_requests WHERE project_id=? ORDER BY created_at DESC LIMIT ?",
                                     (project_id, limit))
    return await store.fetch_all("SELECT * FROM image_requests ORDER BY created_at DESC LIMIT ?", (limit,))


async def get(store, req_id):
    return await store.fetch_one("SELECT * FROM image_requests WHERE id=?", (req_id,))


async def enqueue(store, fields, *, confirm_card):
    if not confirm_card or not fields["message_id"]:
        await store.insert("image_requests", fields)
        return fields["callback_tag"], True
    pid, mid = fields["project_id"], fields["message_id"]
    async with store.transaction() as conn:
        async with conn.execute("SELECT action_type,action_state,action_result,session_id FROM chat_messages WHERE id=? AND project_id=?",
                                (mid, pid)) as cur:
            card = await cur.fetchone()
        if not card or (fields["session_id"] and fields["session_id"] != card["session_id"]):
            raise CardMissing("当前项目或会话没有这张生图卡片")
        if card["action_type"] != "generate_image":
            raise CardConflict("这不是待确认的生图卡片")
        if card["action_state"] == "executed":
            # 用真实队列中的占位符，不信任客户端可补充的 action_result。
            async with conn.execute("SELECT callback_tag FROM image_requests WHERE project_id=? AND message_id=? "
                                    "AND requester='chat' ORDER BY created_at,rowid LIMIT 1", (pid, mid)) as cur:
                prior = await cur.fetchone()
            if prior:
                return prior["callback_tag"], False
        if card["action_state"] not in (None, "", "pending"):
            raise CardConflict("生图卡片已处理")
        await conn.execute(
            """INSERT INTO image_requests(id,project_id,ticket_id,requester,prompt,engine,style,aspect_ratio,image_size,
                       callback_doc,callback_tag,callback_media_path,status,session_id,message_id,created_at,updated_at)
               VALUES(:id,:project_id,:ticket_id,:requester,:prompt,:engine,:style,:aspect_ratio,:image_size,
                      :callback_doc,:callback_tag,:callback_media_path,:status,:session_id,:message_id,:created_at,:updated_at)""",
            {**fields, "session_id": card["session_id"]})
        await conn.execute("UPDATE chat_messages SET action_state='executed',action_result=? WHERE project_id=? AND id=?",
                           (json.dumps({"tag": fields["callback_tag"]}), pid, mid))
    return fields["callback_tag"], True
