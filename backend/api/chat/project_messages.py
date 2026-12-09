"""项目聊天：发送消息与建立回复流。"""
import logging

import config
from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from optional_effects import best_effort
from repositories import chat_recording, projects as project_repo, tickets as ticket_repo
from .payloads import ChatRequest, ChatResponse

logger = logging.getLogger("chat")


def register(router, *, get_store, build_context, agent_reply, legacy_reply, stream):
    @router.post("", response_model=ChatResponse)
    async def chat_with_ai(project_id: str, req: ChatRequest):
        """全局聊天 — 用户与 AI 自由对话 + 指令操作

        双轨：
        - CHAT_USE_AGENT=true（P3 起默认）→ 走 ChatAssistantAgent + tool_use；
          任何异常自动降级到旧 [ACTION:XXX] 文本协议路径，保证 SLA
        - CHAT_USE_AGENT=false → 直接走旧路径
        """
        db = get_store()

        # 校验项目存在
        project = await project_repo.get_project(db, project_id)
        if not project:
            raise HTTPException(404, "项目不存在")

        # 获取项目上下文
        project_context = await build_context(project_id, project)

        if config.settings.CHAT_USE_AGENT:
            try:
                return await agent_reply(project_id, project, project_context, req)
            except HTTPException:
                # 业务级错误（404 等）不降级，直接抛
                raise
            except Exception as e:
                logger.warning(
                    "新路径失败，降级到旧 [ACTION:XXX] 文本协议路径: %s: %s",
                    type(e).__name__, e,
                )
                # 落地一条 fallback 事件，方便统计 new-path 失败率
                with best_effort("chat fallback log"):
                    await chat_recording.log_fallback(db, project_id, f"{type(e).__name__}: {e}")

        return await legacy_reply(project_id, project, project_context, req)

    @router.post("/stream")
    async def chat_stream(project_id: str, req: ChatRequest):
        """
        流式聊天：返回 text/event-stream，逐 token 推送。
        前端用 fetch + ReadableStream 消费。
        """
        db = get_store()
        project = await project_repo.get_project(db, project_id)
        if not project:
            raise HTTPException(404, "项目不存在")

        project_context = await build_context(project_id, dict(project))
        # 前端传入聚焦工单 → Checkpoint 写前快照可归属到该工单
        if req.ticket_id:
            trow = await ticket_repo.identity_for_project(db, req.ticket_id, project_id)
            if trow:
                project_context["ticket_id"] = req.ticket_id

        return StreamingResponse(
            stream(project_id, dict(project), project_context, req),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",  # 禁止 nginx 缓冲
            },
        )

    return chat_with_ai, chat_stream
