"""删除一个属于指定项目（或全局）的聊天会话。"""
import logging

from database import db

logger = logging.getLogger(__name__)


async def delete_owned_session(project_id: str | None, session_id: str) -> bool:
    # 全局会话归属为 SQL NULL，消息表使用项目占位符以满足外键约束。
    message_project = "__global__" if project_id is None else project_id
    async with db.write_transaction() as conn:
        async with conn.execute("DELETE FROM chat_sessions WHERE id = ? AND project_id IS ?",
                                (session_id, project_id)) as cursor:
            if not cursor.rowcount:
                return False
        await conn.execute("DELETE FROM chat_messages WHERE session_id = ? AND project_id = ?",
                           (session_id, message_project))

    try:
        from materials.registry import material_registry
        await material_registry.delete_session(session_id)
    except Exception:
        logger.warning("会话 %s 的聊天记录已删除，素材清理失败", session_id, exc_info=True)
    return True
