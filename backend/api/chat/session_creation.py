"""聊天面板创建项目会话和全局会话的入口。"""
from fastapi import APIRouter
from pydantic import BaseModel, Field

from services.chat.session_creation import create_chat_session

project_router = APIRouter()
global_router = APIRouter()


class SessionCreateRequest(BaseModel):
    title: str | None = Field(default=None, description="会话标题，不传则后续由首条消息自动设置")
    source: str | None = Field(default=None, description="会话来源：chat=AI助手（默认）/ group=群聊会议")


@project_router.post("/sessions")
async def create_session(project_id: str, req: SessionCreateRequest):
    """新建会话"""
    return await create_chat_session(project_id, req.title, req.source)


@global_router.post("/sessions")
async def create_global_session(req: SessionCreateRequest):
    """新建全局会话"""
    return await create_chat_session(None, req.title, req.source)
