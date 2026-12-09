"""按归属删除聊天记录；数据库提交后才清理素材。"""
import logging

from repositories import chat_history
from database import db

logger = logging.getLogger(__name__)


from repositories.chat_history import _message_project


async def _clean_materials(session_id: str) -> None:
    try:
        from materials.registry import material_registry
        await material_registry.delete_session(session_id)
    except Exception:
        logger.warning("会话 %s 的聊天记录已删除，素材清理失败", session_id, exc_info=True)


async def clear_owned_sessions(project_id: str | None) -> int:
    session_ids = await chat_history.clear_sessions(db, project_id)
    for sid in session_ids:
        await _clean_materials(sid)
    return len(session_ids)


async def delete_owned_session(project_id: str | None, session_id: str) -> bool:
    if not await chat_history.remove_session(db, project_id, session_id):
        return False

    await _clean_materials(session_id)
    return True
