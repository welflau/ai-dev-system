"""旧动作入口；规则与聊天 API 共用，兼容既有调用签名。"""
from typing import Optional, Sequence

from database import db
from project_traits import (
    INACTIVE_REQUIREMENT_STATUSES, VIDEO_TRAITS, VIDEO_WEB_REQ_REJECT, is_video_traits,
    looks_like_web_product, parse_traits, video_chat_routing_section, web_requirement_rejection,
)
from repositories import projects as project_repo


async def load_project_traits(project_id: str) -> list[str]:
    return await project_repo.chat_traits(db, project_id)


async def reject_web_requirement_for_video(
    project_id: str, title: str, description: str = "", traits: Optional[Sequence[str]] = None,
) -> Optional[str]:
    if traits is None:
        traits = await load_project_traits(project_id)
    return web_requirement_rejection(traits, title, description)
