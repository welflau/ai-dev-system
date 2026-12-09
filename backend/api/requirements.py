"""
AI 自动开发系统 - 需求 API
"""
import json
from fastapi import APIRouter, HTTPException, BackgroundTasks
from repositories import requirement_deletion, requirement_lifecycle
from services import requirement_pipeline
from repositories import requirements as requirement_repo
from repositories import projects as project_repo
from database import db

from repositories import requirement_intake
import requirement_submission
from runtime_facade import get_orchestrator
from models import (
    RequirementCreate,
    RequirementUpdate,
    STATUS_LABELS,
)
from utils import now_iso
from events import event_manager

router = APIRouter(prefix="/api/projects/{project_id}/requirements", tags=["requirements"])


@router.post("")
async def create_requirement(project_id: str, req: RequirementCreate, background_tasks: BackgroundTasks):
    """提交需求（创建后自动触发拆单）"""
    # 校验项目存在
    project = await project_repo.get_project(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")

    return await requirement_submission.create(
        db, project_id, req.title, req.description, req.priority.value, module=req.module, tags=req.tags,
        use_aigc=req.use_aigc, schedule=lambda pid, rid: background_tasks.add_task(get_orchestrator().handle_requirement, pid, rid))


@router.get("")
async def list_requirements(project_id: str, status: str = None):
    """获取需求列表"""
    rows = await requirement_repo.list_with_ticket_counts(db, project_id, status)
    return {"requirements": rows, "total": len(rows)}


@router.get("/{req_id}")
async def get_requirement(project_id: str, req_id: str):
    """获取需求详情"""
    req = await requirement_repo.get_for_project(db, requirement_id=req_id, project_id=project_id)
    if not req:
        raise HTTPException(404, "需求不存在")

    tickets = await requirement_repo.tickets_with_child_counts(db, project_id, req_id)
    for ticket in tickets:
        ticket["status_label"] = STATUS_LABELS.get(ticket["status"], ticket["status"])
    logs = await requirement_repo.recent_logs(db, project_id, req_id)
    return {**req, "tickets": tickets, "logs": logs}


@router.put("/{req_id}")
async def update_requirement(project_id: str, req_id: str, req: RequirementUpdate):
    """更新需求"""
    existing = await requirement_repo.get_for_project(db, requirement_id=req_id, project_id=project_id)
    if not existing:
        raise HTTPException(404, "需求不存在")

    update_data = {}
    if req.title is not None:
        update_data["title"] = req.title
    if req.description is not None:
        update_data["description"] = req.description
    if req.priority is not None:
        update_data["priority"] = req.priority
    if req.module is not None:
        update_data["module"] = req.module
    if req.tags is not None:
        update_data["tags"] = json.dumps(req.tags)

    if update_data:
        update_data["updated_at"] = now_iso()
        await requirement_repo.update_for_project(db, project_id, req_id, update_data)

    return await get_requirement(project_id, req_id)


@router.delete("/{req_id}/permanent")
async def delete_requirement(project_id: str, req_id: str):
    """永久删除需求（物理删除，同时清理关联工单、子任务、日志、产物、LLM会话）"""
    if not await requirement_deletion.delete_for_project(db, project_id, req_id):
        raise HTTPException(404, "需求不存在")
    return {"message": "需求已永久删除"}


@router.delete("/{req_id}")
async def cancel_requirement(project_id: str, req_id: str):
    """取消需求"""
    current, log = await requirement_intake.transition(db, project_id, req_id, cancel=True)
    if not current:
        raise HTTPException(404, "需求不存在")
    if not log:
        raise HTTPException(400, "需求已完成或已取消，无法操作")
    await event_manager.publish_to_project(project_id, "log_added", log)
    return {"message": "需求已取消"}


@router.get("/{req_id}/pipeline")
async def get_requirement_pipeline(project_id: str, req_id: str):
    """获取需求的 Pipeline 视图数据 — 蓝盾风格，按阶段分组 + Job + 子任务 + 耗时"""
    view = await requirement_pipeline.report(db, project_id, req_id)
    if view is None:
        raise HTTPException(404, "需求不存在")
    return view


def _ticket_stage_status(ticket_status: str, stage_set: set, past_set: set, pre_set: set) -> str:
    return requirement_pipeline.ticket_stage_status(ticket_status, stage_set, past_set, pre_set)


@router.post("/{req_id}/decompose")
async def decompose_requirement(project_id: str, req_id: str, background_tasks: BackgroundTasks):
    """触发需求拆单 — 由 ProductAgent 执行"""
    current, started = await requirement_submission.analyze(
        db, project_id, req_id, lambda pid, rid: background_tasks.add_task(get_orchestrator().handle_requirement, pid, rid),
        publish_log=True)
    if not current:
        raise HTTPException(404, "需求不存在")
    if not started:
        if current["status"] == "analyzing":
            return {"message": "需求正在分析中，请稍候", "status": "analyzing"}
        raise HTTPException(400, f"当前状态「{current['status']}」不允许拆单")
    return {"message": "需求分析已启动", "status": "analyzing"}


@router.post("/{req_id}/rerun")
async def rerun_requirement(project_id: str, req_id: str, background_tasks: BackgroundTasks):
    """重新执行已完成的需求 — 重置工单状态，重新走开发流程"""
    try:
        return await requirement_lifecycle.rerun(db, project_id, req_id)
    except requirement_lifecycle.RequirementNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
