"""聊天会话消息详情；项目路由兼容历史工单卡的读取时回填。"""
from fastapi import APIRouter

from services.chat.session_messages import fetch_global_messages, fetch_project_messages

project_router = APIRouter()
global_router = APIRouter()


@project_router.get("/sessions/{session_id}/messages")
async def get_session_messages(project_id: str, session_id: str, limit: int = 200):
    """获取指定会话的消息列表"""
    return {"messages": await fetch_project_messages(project_id, session_id, limit), "session_id": session_id}


@global_router.get("/sessions/{session_id}/messages")
async def get_global_session_messages(session_id: str, limit: int = 200):
    """获取全局会话消息"""
    return {"messages": await fetch_global_messages(session_id, limit), "session_id": session_id}
