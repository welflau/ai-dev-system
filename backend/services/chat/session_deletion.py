"""按归属删除聊天记录；数据库提交后才清理素材。"""
import logging

from database import db

logger = logging.getLogger(__name__)


def _message_project(project_id: str | None) -> str:
    # 全局会话归属为 SQL NULL，消息表使用项目占位符以满足外键约束。
    return "__global__" if project_id is None else project_id


async def _clean_materials(session_id: str) -> None:
    try:
        from materials.registry import material_registry
        await material_registry.delete_session(session_id)
    except Exception:
        logger.warning("会话 %s 的聊天记录已删除，素材清理失败", session_id, exc_info=True)


async def clear_owned_sessions(project_id: str | None) -> int:
    async with db.write_transaction() as conn:
        async with conn.execute("SELECT id FROM chat_sessions WHERE project_id IS ?", (project_id,)) as cur:
            session_ids = [row["id"] for row in await cur.fetchall()]
        if not session_ids:
            return 0
        await conn.execute(
            "DELETE FROM chat_messages WHERE project_id = ? AND session_id IN "
            "(SELECT id FROM chat_sessions WHERE project_id IS ?)",
            (_message_project(project_id), project_id),
        )
        await conn.execute("DELETE FROM chat_sessions WHERE project_id IS ?", (project_id,))

    for sid in session_ids:
        await _clean_materials(sid)
    return len(session_ids)


async def delete_owned_session(project_id: str | None, session_id: str) -> bool:
    async with db.write_transaction() as conn:
        async with conn.execute("DELETE FROM chat_sessions WHERE id = ? AND project_id IS ?",
                                (session_id, project_id)) as cursor:
            if not cursor.rowcount:
                return False
        await conn.execute("DELETE FROM chat_messages WHERE session_id = ? AND project_id = ?",
                           (session_id, _message_project(project_id)))

    await _clean_materials(session_id)
    return True
