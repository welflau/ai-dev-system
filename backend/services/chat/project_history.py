"""项目聊天面板的历史回退：跨会话取最近消息，按时间正序显示。"""
import json

from database import db
from .message_fields import decode_message


def _history_message(row):
    msg = decode_message(row)
    if msg["role"] != "assistant" or (msg.get("content") or "").strip():
        return msg

    # 仅补显示文案，保留历史动作原文；旧值不一定是 JSON 对象。
    try:
        action = json.loads(msg.get("action_data") or "{}")
    except (ValueError, TypeError, RecursionError):
        action = None
    if not isinstance(action, dict):
        action = {}
    if action.get("type") == "document_generated":
        name = action.get("title", action.get("path", "文档"))
        msg["content"] = f"文档「{name}」已生成。"
    else:
        msg["content"] = action.get("message") or "操作已完成。"
    return msg


async def read_project_history(project_id: str, limit: int) -> list[dict] | None:
    """不存在的项目返回 None；存在但没有历史时返回空列表。"""
    if not await db.fetch_one("SELECT id FROM projects WHERE id = ?", (project_id,)):
        return None
    rows = await db.fetch_all(
        """SELECT * FROM chat_messages WHERE project_id = ?
           ORDER BY created_at DESC, id DESC LIMIT ?""", (project_id, limit),
    )
    return [_history_message(row) for row in reversed(rows)]
