"""刷新群聊面板时读取黑板快照。"""
from fastapi import APIRouter

from services.chat.blackboard import load_blackboard

router = APIRouter()


@router.get("/group/board")
async def get_group_board(project_id: str, session_id: str):
    """加载某场群聊的黑板快照（刷新还原用）"""
    return {"board": await load_blackboard(project_id, session_id)}
