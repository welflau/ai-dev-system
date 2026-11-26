"""项目聊天面板的历史消息入口。"""
from fastapi import APIRouter, HTTPException

from services.chat.project_history import read_project_history

router = APIRouter()


@router.get("/history")
async def get_chat_history(project_id: str, limit: int = 50):
    """获取项目全局聊天历史"""
    messages = await read_project_history(project_id, limit)
    if messages is None:
        raise HTTPException(404, "项目不存在")
    return {"messages": messages, "total": len(messages)}
