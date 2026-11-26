"""删除一个属于指定项目（或全局）的聊天会话。"""
import logging

from database import db

logger = logging.getLogger(__name__)


async def delete_owned_session(project_id: str | None, session_id: str) -> bool:
    owner = (session_id, project_id)
    if not await db.fetch_one("SELECT id FROM chat_sessions WHERE id = ? AND project_id IS ?", owner):
        return False

    try:
        from materials.registry import material_registry
        await material_registry.delete_session(session_id)
    except Exception:
        logger.warning("会话 %s 的素材清理失败，继续删除聊天记录", session_id, exc_info=True)

    # 全局会话归属为 SQL NULL，消息表使用项目占位符以满足外键约束。
    message_project = "__global__" if project_id is None else project_id
    await db.delete("chat_messages", "session_id = ? AND project_id = ?", (session_id, message_project))
    await db.delete("chat_sessions", "id = ? AND project_id IS ?", owner)
    return True
