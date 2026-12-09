"""聊天消息与所属会话的标题、条数和活动时间在一次事务中落库。"""
import json
from utils import generate_id, now_iso


async def _ensure(conn, session_id, project_id, title, timestamp):
    await conn.execute("INSERT INTO chat_sessions(id,project_id,title,created_at,updated_at) VALUES(?,?,?,?,?) "
                       "ON CONFLICT(id) DO NOTHING", (session_id, project_id, title, timestamp, timestamp))


async def ensure_session(store, session_id, project_id, title="新对话"):
    async with store.transaction() as conn:
        await _ensure(conn, session_id, project_id, title, now_iso())


def short_title(message):
    return message[:30] + ("…" if len(message) > 30 else "")


async def title_if_default(store, session_id, message):
    await store.execute("UPDATE chat_sessions SET title=?,updated_at=? WHERE id=? AND title IN ('新对话','历史对话')",
                        (short_title(message), now_iso(), session_id))


async def append(store, message):
    owner = None if message["project_id"] == "__global__" else message["project_id"]
    sid, timestamp = message["session_id"], message["created_at"]
    async with store.transaction() as conn:
        await _ensure(conn, sid, owner, "新对话", timestamp)
        await conn.execute(
            """INSERT INTO chat_messages(id,project_id,role,content,action_type,action_data,images_json,
                       thinking_json,session_id,turn_id,speaker,kind,api_format,cli_type,llm_model,created_at)
               VALUES(:id,:project_id,:role,:content,:action_type,:action_data,:images_json,:thinking_json,
                      :session_id,:turn_id,:speaker,:kind,:api_format,:cli_type,:llm_model,:created_at)""", message)
        # 历史客户端可能在多个项目都用 "default"。保留原消息键，只更新当前作用域的会话头。
        await conn.execute(
            """UPDATE chat_sessions SET
                   title=CASE WHEN ? AND title IN ('新对话','历史对话') THEN ? ELSE title END,
                   updated_at=?,last_active_at=?,message_count=COALESCE(message_count,0)+1
               WHERE id=? AND project_id IS ?""",
            (message["role"] == "user", short_title(message["content"]) if message["role"] == "user" else None,
             timestamp, timestamp, sid, owner))


async def finish_turn(store, project_id, session_id, status):
    owner = None if project_id == "__global__" else project_id
    await store.execute("UPDATE chat_sessions SET last_status=?,last_active_at=? WHERE id=? AND project_id IS ?",
                        (status, now_iso(), session_id, owner))

async def acknowledge_card(store, project_id, message_id, requested, detail):
    """第一次决定生效；同态确认可补充显示字段，但不能覆盖服务端已保存的 ID。"""
    async with store.transaction() as conn:
        async with conn.execute("SELECT action_state,action_result FROM chat_messages WHERE project_id=? AND id=?",
                                (project_id,message_id)) as cur:
            row = await cur.fetchone()
        if row is None:
            return "missing"
        previous = row["action_state"]
        if previous not in (None, "", "pending", requested):
            return "conflict"
        result = row["action_result"]
        if detail is not None:
            if previous == requested and result:
                try:
                    saved = json.loads(result)
                except (TypeError,ValueError):
                    saved = None
                if isinstance(saved, dict):
                    result = json.dumps({**detail, **saved}, ensure_ascii=False)
            else:
                result = json.dumps(detail, ensure_ascii=False)
        await conn.execute("UPDATE chat_messages SET action_state=?,action_result=? WHERE project_id=? AND id=?",
                           (requested,result,project_id,message_id))
        return "ok"


async def copy_global_history(store, source, project_id):
    """只复制全局创建会话中的消息。保留已处理卡片状态，整份记录一次可见。"""
    if project_id == "__global__":
        return 0
    async with store.transaction() as conn:
        async with conn.execute(
            """SELECT role,content,action_type,action_data,action_state,action_result,images_json,
                      thinking_json,speaker,kind,api_format,cli_type,llm_model,created_at
               FROM chat_messages WHERE session_id=? AND project_id='__global__' ORDER BY created_at,rowid""", (source,),
        ) as cur:
            messages = await cur.fetchall()
        if not messages:
            return 0
        sid, ts = generate_id("sess-"), now_iso()
        await conn.execute("INSERT INTO chat_sessions(id,project_id,title,created_at,updated_at,last_active_at,message_count) "
                           "VALUES(?,?,'📌 项目创建对话',?,?,?,?)", (sid,project_id,ts,ts,ts,len(messages)))
        await conn.executemany(
            """INSERT INTO chat_messages(id,project_id,session_id,role,content,action_type,action_data,action_state,
                   action_result,images_json,thinking_json,speaker,kind,api_format,cli_type,llm_model,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [(generate_id("MSG"), project_id, sid, *row) for row in messages],
        )
        return len(messages)


async def history_window(store, project_id, session_id, limit):
    owner = None if project_id == "__global__" else project_id
    header = await store.fetch_one("SELECT last_status FROM chat_sessions WHERE id=? AND project_id IS ?", (session_id,owner))
    if header and header.get("last_status") == "poisoned":
        return []
    return await store.fetch_all(
        """SELECT role, content, images_json FROM (
               SELECT role, content, images_json, created_at, id FROM chat_messages
               WHERE session_id = ? AND project_id = ?
                 AND role IN ('user', 'assistant')
               ORDER BY created_at DESC, id DESC
               LIMIT ?
           )
           ORDER BY created_at ASC, id ASC""",
        (session_id, project_id, limit),
    )


async def session_in_scope(store, session_id, project_id):
    # 多个旧客户端共用 default 字符串；有本项目的消息时仍可用自己的默认会话。
    return await store.fetch_one(
        """SELECT 1 AS present WHERE EXISTS(SELECT 1 FROM chat_sessions WHERE id=? AND project_id IS ?)
           OR (?='default' AND EXISTS(SELECT 1 FROM chat_messages WHERE session_id=? AND project_id=?))""",
        (session_id, project_id, session_id, session_id, project_id or "__global__"))


async def log_fallback(store, project_id, reason):
    await store.insert("ticket_logs", dict(id=generate_id("LOG"), project_id=project_id, agent_type="ChatAssistant",
                       action="chat_fallback", detail=json.dumps({"reason":reason[:500]}, ensure_ascii=False),
                       level="warning", created_at=now_iso()))


async def last_call_tokens(store, project_id, session_id):
    # llm_conversations 的会话关联是 turn_id，不是 session_id；历史无轮次记录不可归属。
    return await store.fetch_one(
        """SELECT c.input_tokens,c.output_tokens FROM llm_conversations c
           WHERE (c.project_id IS ? OR (? IS NULL AND c.project_id='__global__'))
             AND EXISTS(SELECT 1 FROM chat_messages m WHERE m.project_id=? AND m.session_id=? AND m.turn_id=c.turn_id)
           ORDER BY c.created_at DESC,c.rowid DESC LIMIT 1""",
        (project_id, project_id, project_id or "__global__", session_id))


async def import_history(store, sid, project_id, title, rows):
    stamp = now_iso()
    async with store.transaction() as conn:
        await conn.execute("INSERT INTO chat_sessions(id,project_id,title,created_at,updated_at,message_count) VALUES(?,?,?,?,?,?)",
                           (sid,project_id,title,stamp,stamp,len(rows)))
        await conn.executemany("INSERT INTO chat_messages(id,project_id,role,content,images_json,session_id,created_at) "
                               "VALUES(?,?,?,?,?,?,?)", rows)
