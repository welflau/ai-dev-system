"""工单和需求的日志、时间线、模型调用、产物及命令记录。"""
from fastapi import HTTPException, Request
from services.media_previews import bind_preview_links
from services import ticket_views
from repositories import ticket_timeline as timeline_repo
from services import ticket_timeline
from repositories import ticket_logs as ticket_logs_repo
from repositories import artifacts as artifact_repo
from repositories import conversations as conversation_repo
from repositories import ticket_commands as command_repo


def register_logs(router, *, get_store):
    @router.get("/api/projects/{project_id}/logs")
    async def get_project_logs(project_id: str, limit: int = 100, offset: int = 0):
        return await timeline_repo.project_logs(get_store(), project_id, limit, offset)

    @router.get("/api/tickets/{ticket_id}/logs")
    async def get_ticket_logs(ticket_id: str):
        """工单级日志"""
        logs = await ticket_logs_repo.for_ticket(get_store(), ticket_id)
        return {"logs": logs, "total": len(logs)}

    @router.get("/api/tickets/{ticket_id}/command-logs")
    async def get_ticket_command_logs(ticket_id: str, include_noise: int = 0):
        return await timeline_repo.command_logs(get_store(), ticket_id, include_noise)

    @router.get("/api/ticket-command-logs/{record_id}")
    async def get_command_log(record_id: str):
        """单条命令记录全量（刷新页面后前端按 id 直接拉，不依赖内存）。"""
        row = await command_repo.get_record(get_store(), record_id)
        if not row:
            raise HTTPException(status_code=404, detail="命令记录不存在")
        return row

    @router.get("/api/tickets/{ticket_id}/timeline")
    async def get_ticket_timeline(ticket_id: str, request: Request = None):
        result = await ticket_timeline.view(get_store(), ticket_id)
        if request is not None:
            bind_preview_links(result["timeline"], str(request.base_url).rstrip("/"))
        return result

    return (
        get_project_logs,
        get_ticket_logs,
        get_ticket_command_logs,
        get_command_log,
        get_ticket_timeline,
    )


def register_reports(router, *, get_store):
    @router.get("/api/requirements/{req_id}/logs")
    async def get_requirement_logs(req_id: str):
        """需求级日志"""
        logs = await ticket_logs_repo.for_requirement(get_store(), req_id)
        return {"logs": logs, "total": len(logs)}

    @router.get("/api/projects/{project_id}/stats")
    async def get_project_stats(project_id: str):
        """项目统计数据"""
        return await ticket_views.get_project_stats(get_store(), project_id)

    @router.get("/api/tickets/{ticket_id}/llm-logs")
    async def get_ticket_llm_logs(ticket_id: str):
        """获取工单关联的 LLM 会话记录"""
        logs = await conversation_repo.for_ticket(get_store(), ticket_id)
        return {"conversations": logs, "total": len(logs)}

    @router.get("/api/requirements/{req_id}/llm-logs")
    async def get_requirement_llm_logs(req_id: str):
        """获取需求关联的 LLM 会话记录"""
        logs = await conversation_repo.for_requirement(get_store(), req_id)
        return {"conversations": logs, "total": len(logs)}

    @router.get("/api/tickets/{ticket_id}/artifacts")
    async def get_ticket_artifacts(ticket_id: str):
        """获取工单产出文件"""
        artifacts = await artifact_repo.for_ticket(get_store(), ticket_id)
        return {"artifacts": artifacts, "total": len(artifacts)}

    @router.get("/api/requirements/{req_id}/artifacts")
    async def get_requirement_artifacts(req_id: str):
        """获取需求关联的全部产出文件"""
        artifacts = await artifact_repo.for_requirement(get_store(), req_id)
        return {"artifacts": artifacts, "total": len(artifacts)}

    return (
        get_requirement_logs,
        get_project_stats,
        get_ticket_llm_logs,
        get_requirement_llm_logs,
        get_ticket_artifacts,
        get_requirement_artifacts,
    )


def register_commands(router, *, get_store):
    @router.get("/api/tickets/{ticket_id}/commands")
    async def get_ticket_commands(ticket_id: str):
        """获取工单执行命令列表"""
        commands = await command_repo.for_ticket(get_store(), ticket_id)
        return {"commands": commands, "total": len(commands)}

    @router.get("/api/requirements/{requirement_id}/commands")
    async def get_requirement_commands(requirement_id: str):
        """获取需求下所有执行命令"""
        commands = await command_repo.for_requirement(get_store(), requirement_id)
        return {"commands": commands, "total": len(commands)}

    @router.get("/api/projects/{project_id}/ticket-graph")
    async def get_ticket_graph(project_id: str, requirement_id: str = None):
        """获取工单关系图数据（节点 + 边）"""
        return await ticket_views.graph(get_store(), project_id, requirement_id)

    return get_ticket_commands, get_requirement_commands, get_ticket_graph
