"""项目与全局会话共用同一条创建规则。"""
from repositories import chat_history as chat_history_repo
from database import db
from utils import generate_id, now_iso


async def create_chat_session(project_id: str | None, title: str | None, source: str | None):
    session_id = generate_id("sess-")
    title = title or "新对话"
    now = now_iso()
    await chat_history_repo.add_session(db, {
        "id": session_id, "project_id": project_id,
        "title": title, "source": source or "chat",
        "created_at": now, "updated_at": now,
    })
    return {"id": session_id, "title": title, "created_at": now}
