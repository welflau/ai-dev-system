"""转换会话消息的存储格式；只有项目会话会回填历史工单卡。"""
import json
import logging

from database import db
from utils import now_iso

logger = logging.getLogger("chat")


def _decode_message(row: dict) -> dict:
    msg = dict(row)
    msg["images"] = json.loads(msg.pop("images_json", None) or "[]")
    msg["thinking"] = json.loads(msg.pop("thinking_json", None) or "null") or []
    raw = msg.get("action_result")
    if isinstance(raw, str) and raw:
        try:
            msg["action_result"] = json.loads(raw)
        except (ValueError, RecursionError):
            pass  # 历史纯文本结果按原值返回。
    return msg


async def fetch_project_messages(project_id: str, session_id: str, limit: int):
    rows = await db.fetch_all(
        """SELECT * FROM chat_messages
           WHERE project_id = ? AND session_id = ?
           ORDER BY created_at ASC, id ASC LIMIT ?""",
        (project_id, session_id, limit),
    )
    messages = []
    for row in rows:
        msg = _decode_message(row)
        await _heal_pending_direct_ticket_card(project_id, msg)
        messages.append(msg)
    return messages


async def fetch_global_messages(session_id: str, limit: int):
    rows = await db.fetch_all(
        """SELECT * FROM chat_messages
           WHERE session_id = ? AND project_id = '__global__'
           ORDER BY created_at ASC LIMIT ?""",
        (session_id, limit),
    )
    return [_decode_message(row) for row in rows]


async def _heal_pending_direct_ticket_card(project_id: str, msg: dict) -> None:
    """历史草稿卡若工单已建但 action_state 仍 pending，按标题回填为 executed。"""
    if msg.get("action_type") != "confirm_direct_ticket":
        return
    state = (msg.get("action_state") or "pending").strip() or "pending"
    if state != "pending":
        return
    try:
        ad = msg.get("action_data")
        if isinstance(ad, str):
            ad = json.loads(ad or "{}")
        elif not isinstance(ad, dict):
            ad = {}
        title = (ad.get("title") or "").strip()
        if not title:
            return
        ticket = await db.fetch_one(
            """SELECT id, title, created_at FROM tickets
               WHERE project_id = ? AND title = ? AND status != 'cancelled'
               ORDER BY created_at DESC LIMIT 1""",
            (project_id, title),
        )
        if not ticket:
            return
        ar = {"ticket_id": ticket["id"], "title": title, "at": ticket.get("created_at") or now_iso()}
        await db.execute(
            "UPDATE chat_messages SET action_state='executed', action_result=? WHERE id=?",
            (json.dumps(ar, ensure_ascii=False), msg["id"]),
        )
        msg["action_state"] = "executed"
        msg["action_result"] = ar
        logger.info("heal confirm_direct_ticket: msg=%s → ticket=%s", msg["id"][:12], ticket["id"][:12])
    except Exception as e:
        logger.debug("heal confirm_direct_ticket 失败: %s", e)
