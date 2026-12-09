"""人工决定和确认卡一起写入；过期卡不会推进工单。"""
import json

from repositories.ticket_state import record_in_transaction


async def decide(store, ticket, message_id, action, target, reason, *, evidence=None):
    pid, tid = ticket["project_id"], ticket["id"]
    async with store.transaction() as conn:
        if message_id:
            async with conn.execute("SELECT project_id,action_type,action_data,action_state FROM chat_messages WHERE id=?",
                                    (message_id,)) as cursor:
                row = await cursor.fetchone()
            # CLI 标记可以引用尚未写入 chat_messages 的卡；存在的消息必须与操作一致。
            if row:
                try:
                    data = json.loads(row["action_data"] or "{}")
                except (TypeError, ValueError):
                    return None
                if (row["project_id"] != pid or row["action_type"] != "confirm_video_gate" or not isinstance(data, dict)
                        or data.get("ticket_id") != tid or (row["action_state"] or data.get("_state") or "pending") != "pending"):
                    return None
        async def finish_trial(connection, timestamp):
            await connection.execute("UPDATE tickets SET completed_at=?,active_run_id=NULL WHERE id=? AND project_id=?",
                                     (timestamp, tid, pid))

        log = await record_in_transaction(conn, project_id=pid, ticket_id=tid, expected=ticket["status"], target=target,
                                          expected_run=ticket.get("active_run_id"), agent="Operator",
                                          action=f"video_gate_{action}", detail={"reason": reason, "message_id": message_id, **(evidence or {})},
                                          write_related=finish_trial if action == "finish_trial" else None)
        if log and message_id:
            await conn.execute("UPDATE chat_messages SET action_state=? WHERE id=? AND project_id=? AND action_type='confirm_video_gate'",
                               ("cancelled" if action == "reject" else "executed", message_id, pid))
        return log
