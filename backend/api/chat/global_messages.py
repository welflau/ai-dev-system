"""全局聊天的对话入口、项目摘要与思考频道。"""
import asyncio
import json

from fastapi import Request
from fastapi.responses import StreamingResponse
from sse_starlette.sse import EventSourceResponse
from repositories import projects as project_repo
from services.chat.message_recording import record_global_reply
from .payloads import GlobalChatRequest, GlobalChatResponse


def register_messages(router, *, stream, reply, save_message, copy_history):
    @router.post("/stream")
    async def global_chat_stream(req: GlobalChatRequest):
        """全局聊天流式版：text/event-stream，逐 token 推送，与项目聊天流式接口同格式。"""
        return StreamingResponse(
            stream(req),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @router.post("", response_model=GlobalChatResponse)
    async def global_chat_with_ai(req: GlobalChatRequest):
        """全局聊天（项目列表页）— ChatAssistantAgent + tool_use"""
        result, _thinking_steps = await reply(req)
        await record_global_reply(req, result, _thinking_steps, save_message, copy_history)
        return result

    return global_chat_stream, global_chat_with_ai


def register_thinking(router, open_reader):
    @router.get("/thinking-stream")
    async def global_chat_thinking_stream(session_id: str, request: Request):
        """全局聊天思考日志 SSE 流（按 session_id 隔离，供前端实时展示工具调用进度）"""
        reader = open_reader(session_id)

        async def generator():
            with reader as queue:
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=1.0)
                        if event is None:
                            queue.put_nowait(None)  # 同一轮的其他读者也必须退出。
                            break
                        yield {"event": "chat_thinking_log", "data": json.dumps(event, ensure_ascii=False)}
                    except asyncio.TimeoutError:
                        yield {"event": "ping", "data": "{}"}   # keepalive

        return EventSourceResponse(generator())

    return global_chat_thinking_stream


def register_project_list(router, get_store):
    @router.get("/projects-brief")
    async def get_projects_brief():
        """获取项目简要列表（用于 AI 聊天上下文）"""
        db = get_store()
        projects = await project_repo.brief_for_chat(db)
        return {"projects": projects, "total": len(projects)}

    return get_projects_brief
