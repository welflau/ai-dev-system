"""子任务状态的读写。"""
from fastapi import HTTPException
from repositories import subtasks as subtask_repo
from utils import now_iso


def register(router, *, get_store):
    @router.get("/api/tickets/{ticket_id}/subtasks")
    async def list_subtasks(ticket_id: str):
        """获取子任务列表"""
        subtasks = await subtask_repo.for_ticket(get_store(), ticket_id)
        return {"subtasks": subtasks, "total": len(subtasks)}

    @router.put("/api/tickets/{ticket_id}/subtasks/{subtask_id}")
    async def update_subtask(ticket_id: str, subtask_id: str, status: str = None):
        """更新子任务状态"""
        if not await subtask_repo.update_status(get_store(), ticket_id, subtask_id, status, now_iso()):
            raise HTTPException(404, "子任务不存在")
        return {"message": "子任务已更新"}

    return list_subtasks, update_subtask
