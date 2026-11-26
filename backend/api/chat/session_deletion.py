"""清空和单删共用会话归属约定；固定路径 /all 先于动态会话 ID 注册。"""
from fastapi import APIRouter, HTTPException

from services.chat.session_deletion import clear_owned_sessions, delete_owned_session

project_router = APIRouter()
global_router = APIRouter()


@project_router.delete("/sessions/all")
async def delete_all_sessions(project_id: str):
    """清空项目所有会话（消息也一并删除）"""
    return {"deleted": await clear_owned_sessions(project_id)}


@global_router.delete("/sessions/all")
async def delete_all_global_sessions():
    """清空全部全局会话"""
    return {"deleted": await clear_owned_sessions(None)}


async def _delete_session(project_id: str | None, session_id: str):
    if not await delete_owned_session(project_id, session_id):
        raise HTTPException(404, "会话不存在")
    return {"ok": True}


@project_router.delete("/sessions/{session_id}")
async def delete_session(project_id: str, session_id: str):
    """删除单个会话及其消息"""
    return await _delete_session(project_id, session_id)


@global_router.delete("/sessions/{session_id}")
async def delete_global_session(session_id: str):
    """删除单个全局会话"""
    return await _delete_session(None, session_id)
