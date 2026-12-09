"""Board and current-action reads, including the batch view used by live badges."""
from fastapi import HTTPException

from repositories import tickets as ticket_repo
from services import ticket_views, ticket_progress


def register_progress(router, get_store):
    @router.get("/api/projects/{project_id}/tickets/{ticket_id}/current-action")
    async def get_ticket_current_action(project_id: str, ticket_id: str):
        """v0.19.x 工单面板「📍 当前进度」区数据源

        返回 current_action / started_at / latest_log / updated_at + 后端算好的
        elapsed_ms / silence_ms / health，让前端直接渲染不用自己算。
        """
        ticket = await ticket_repo.current_action(get_store(), project_id, ticket_id)
        if not ticket:
            raise HTTPException(404, "工单不存在")

        return ticket_progress.detail(ticket)


    @router.get("/api/projects/{project_id}/_tickets-current-actions")
    async def get_tickets_current_actions(project_id: str, ids: str = ""):
        """批量查多个工单的 current_action。ids=T1,T2,T3 逗号分隔。

        看板页面场景：多工单同屏显示"⚡ 运行中"徽标时批量拉一次，避免 N 个请求。
        """
        id_list = [i.strip() for i in ids.split(",") if i.strip()]
        if not id_list:
            return {"items": {}}

        rows = await ticket_repo.current_actions(get_store(), project_id, id_list)
        return {"items": {r["id"]: r["current_action"] for r in rows}}

    return get_ticket_current_action, get_tickets_current_actions


def register_boards(router, get_store):
    @router.get("/api/projects/{project_id}/board")
    async def get_board(project_id: str, requirement_id: str = None):
        """获取看板数据（按状态分组）"""
        return await ticket_views.get_board(get_store(), project_id, requirement_id)


    @router.get("/api/projects/{project_id}/board/by-module")
    async def get_board_by_module(project_id: str):
        """按模块分组视图"""
        return await ticket_views.get_board_by_module(get_store(), project_id)

    return get_board, get_board_by_module
