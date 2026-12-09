"""群聊成员问答与黑板讨论入口。"""
from fastapi import HTTPException
from fastapi.responses import StreamingResponse

from repositories import projects as project_repo
from services.chat import group_replies
from .payloads import (
    GroupBoardRequest,
    GroupChatRequest,
    GroupChatResponse,
    GroupChatAllResponse,
)


def register_project(router, *, get_store, group_project, save_message, fixed_rounds, moderated):
    @router.post("/group", response_model=GroupChatResponse)
    async def group_chat(project_id: str, req: GroupChatRequest):
        project, context = await group_project(project_id)
        return GroupChatResponse(**await group_replies.replies(req, project, context, save_message=save_message))

    @router.post("/group/all", response_model=GroupChatAllResponse)
    async def group_chat_all(project_id: str, req: GroupChatRequest):
        project, context = await group_project(project_id)
        return GroupChatAllResponse(replies=await group_replies.replies(req, project, context, collective=True))

    @router.post("/group/board")
    async def group_board(project_id: str, req: GroupBoardRequest):
        """多 Agent 群聊黑板 —— 流式 SSE。

        mode=pm（默认）：PM 驱动循环，事件 turn_begin/board_init/pm_goal/pm_action/
              pm_summary/round_begin/agent_thought/agent_message/board_update/
              converge/message_done/error
        mode=legacy：固定回合制辩论（发散+交锋+收敛）
        """
        db = get_store()
        project = await project_repo.get_project(db, project_id)
        if not project:
            raise HTTPException(404, "项目不存在")

        generator = moderated if req.mode == "pm" else fixed_rounds
        return StreamingResponse(
            generator(project_id, dict(project), req),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    return group_chat, group_chat_all, group_board


def register_global(router, save_message):
    @router.post("/group", response_model=GroupChatResponse)
    async def global_group_chat(req: GroupChatRequest):
        return GroupChatResponse(**await group_replies.replies(req, None, {}, save_message=save_message))

    return global_group_chat
