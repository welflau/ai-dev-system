"""CLI 对话续接记录：项目和全局会话隔离，旧轮次不能改写后来建立的会话。"""
import logging

from utils import now_iso

logger = logging.getLogger(__name__)


async def read(store, project_id, session_id):
    if not session_id:
        return ""
    try:
        row = await store.fetch_one("SELECT cli_session_id FROM chat_sessions WHERE id=? AND project_id IS ?",
                                    (session_id, project_id))
        return (row or {}).get("cli_session_id") or ""
    except Exception:
        logger.warning("无法读取 CLI 续接记录", exc_info=True)
        return ""


async def replace(store, project_id, session_id, expected, new):
    if not session_id:
        return False
    try:
        return bool(await store.update("chat_sessions", {"cli_session_id":new or None, "last_active_at":now_iso()},
                    "id=? AND project_id IS ? AND COALESCE(cli_session_id,'')=?", (session_id, project_id, expected or "")))
    except Exception:
        logger.warning("无法更新 CLI 续接记录", exc_info=True)
        return False
