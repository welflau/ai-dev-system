"""读取会话摘要；全局会话与全局消息在旧表中使用不同的项目标记。"""
from repositories import chat_history as chat_history_repo
from database import db


async def fetch_session_summaries(project_id: str | None, limit: int):
    message_project = "__global__" if project_id is None else project_id
    return await chat_history_repo.session_summaries(db, message_project, project_id, limit)
