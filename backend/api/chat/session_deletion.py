"""单会话删除接口；各自的 /sessions/all 需要优先注册。"""
from fastapi import APIRouter, HTTPException

from services.chat.session_deletion import delete_owned_session

project_router = APIRouter()
global_router = APIRouter()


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
