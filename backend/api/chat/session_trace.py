"""会话轨迹的项目和全局入口。"""
from typing import Optional

from fastapi import APIRouter, HTTPException

from services.chat.session_trace import read_trace
from services.chat.session_info import read_session_info

project_router = APIRouter()
global_router = APIRouter()


def _require_session(trace):
    if trace is None:
        raise HTTPException(404, "会话不存在")
    return trace


@project_router.get("/sessions/{session_id}/trace")
async def get_session_trace(session_id: str, project_id: Optional[str] = None):
    """按轮次返回本项目会话的消息、模型与工具调用；历史未分轮消息单独返回。"""
    # HTTP 项目路径总是带 project_id；旧 Python 调用允许省略，由会话表确定归属。
    if project_id is None:
        return _require_session(await read_trace(session_id))
    return _require_session(await read_trace(session_id, owner=project_id))


@global_router.get("/sessions/{session_id}/trace")
async def get_global_session_trace(session_id: str):
    """按轮次返回全局会话的轨迹。"""
    return _require_session(await read_trace(session_id, owner=None))


@project_router.get("/sessions/{session_id}/info")
async def get_project_session_info(project_id: str, session_id: str):
    return _require_session(await read_session_info(session_id, project_id))


@global_router.get("/sessions/{session_id}/info")
async def get_global_session_info(session_id: str):
    return _require_session(await read_session_info(session_id, None))
