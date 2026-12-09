"""聊天附件上传、项目和工单对话检索。"""
import asyncio

from fastapi import File, HTTPException, UploadFile
from repositories import projects as project_repo, tickets as ticket_repo
from services.chat import attachments
from services.chat.ticket_feed import project_feed, ticket_feed


def register(router, get_store):
    @router.post("/upload-attachment")
    async def upload_chat_attachment(project_id: str, file: UploadFile = File(...)):
        raw = await file.read(attachments._MAX_FILE_SIZE + 1)
        try:
            return await asyncio.to_thread(attachments.convert, file.filename or "unknown", raw)
        except attachments.TooLarge as exc:
            raise HTTPException(413, str(exc)) from exc
        except attachments.Unsupported as exc:
            raise HTTPException(415, str(exc)) from exc

    @router.get("/tickets/conversations")
    async def get_all_ticket_conversations(project_id: str):
        """获取项目下所有工单的 AI 对话摘要。"""
        db = get_store()
        if not await project_repo.project_exists(db, project_id):
            raise HTTPException(404, "项目不存在")
        return await project_feed(db, project_id)

    @router.get("/ticket/{ticket_id}/conversations")
    async def get_ticket_conversations(project_id: str, ticket_id: str):
        """获取单工单的完整对话、工具步骤和评论。"""
        db = get_store()
        ticket = await ticket_repo.get_for_project(db, ticket_id=ticket_id, project_id=project_id)
        if not ticket:
            raise HTTPException(404, "工单不存在")
        return await ticket_feed(db, project_id, ticket)

    return upload_chat_attachment, get_all_ticket_conversations, get_ticket_conversations
