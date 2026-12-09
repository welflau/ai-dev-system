"""工单评论的写入、撤回和通知。"""
from fastapi import HTTPException, BackgroundTasks
from repositories import ticket_comments


def register(router, *, get_events, get_store):
    @router.post("/api/tickets/{ticket_id}/comments")
    async def add_ticket_comment(ticket_id: str, body: dict, background_tasks: BackgroundTasks):
        """新增人工评论，保存后立刻异步触发 Agent 回复"""
        content = (body.get("content") or "").strip()
        if not content:
            raise HTTPException(status_code=400, detail="评论内容不能为空")

        reply_to_log_id = body.get("reply_to_log_id") or None
        reply_to_comment_id = body.get("reply_to_comment_id") or None
        try:
            record = await ticket_comments.add(get_store(), ticket_id, content, body.get("phase"), reply_to_log_id, reply_to_comment_id)
        except ticket_comments.InvalidReply as exc:
            raise HTTPException(400, str(exc)) from exc
        if record is None:
            raise HTTPException(404, "工单不存在")
        comment_id, created_at, pid = record

        # SSE 推送
        await get_events().publish_to_project(pid, "comment_added", {
            "ticket_id": ticket_id,
            "comment_id": comment_id,
            "author_type": "human",
            "content": content,
            "reply_to_log_id": reply_to_log_id,
            "reply_to_comment_id": reply_to_comment_id,
            "created_at": created_at,
        })

        # 立刻异步触发 Agent 回复（不阻塞接口响应）
        from orchestrator import orchestrator as _orchestrator
        background_tasks.add_task(
            _orchestrator.reply_to_comment,
            ticket_id=ticket_id,
            project_id=pid,
            comment_content=content,
            comment_id=comment_id,
        )

        return {"id": comment_id, "created_at": created_at}

    @router.delete("/api/tickets/{ticket_id}/comments/{comment_id}")
    async def delete_ticket_comment(ticket_id: str, comment_id: str):
        """删除人工评论（仅允许删除 human 类型）"""
        result = await ticket_comments.delete_human(get_store(), ticket_id, comment_id)
        if result == "missing":
            raise HTTPException(404, "评论不存在")
        if result == "forbidden":
            raise HTTPException(403, "只能删除人工评论")
        return {"ok": True}

    return add_ticket_comment, delete_ticket_comment
