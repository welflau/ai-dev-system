"""项目里程碑 REST 接口，保留原 Python 调用入口。"""
from fastapi import APIRouter, HTTPException, BackgroundTasks

from database import db
from models import MilestoneCreate, MilestoneUpdate, MilestoneStatus
from repositories import projects as project_repo, milestones as records
from services import milestone_planning as planning
from utils import generate_id, now_iso

router = APIRouter(prefix="/api/projects/{project_id}/milestones", tags=["milestones"])


async def generate_roadmap_for_project(project_id, project_name, description):
    return await planning.generate_roadmap(project_id, project_name, description, store=db)


async def auto_associate_requirement(project_id, requirement_id, title, description, ticket_count=0):
    return await planning.auto_associate_requirement(project_id, requirement_id, title, description, ticket_count, store=db)


async def update_milestone_progress(project_id, milestone_id):
    return await planning.update_milestone_progress(project_id, milestone_id, store=db)


async def refresh_all_milestones(project_id):
    return await planning.refresh_all_milestones(project_id, store=db)


@router.get("")
async def list_milestones(project_id: str):
    """获取项目里程碑列表"""
    project = await project_repo.get_project(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")

    milestones = await records.list_for_project(db, project_id)
    return {"milestones": milestones, "total": len(milestones)}


@router.post("")
async def create_milestone(project_id: str, req: MilestoneCreate):
    """手动创建里程碑"""
    project = await project_repo.get_project(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")

    ms_id = generate_id("MS")
    now = now_iso()

    await records.add(db, {
        "id": ms_id,
        "project_id": project_id,
        "title": req.title,
        "description": req.description or "",
        "sort_order": req.sort_order,
        "status": MilestoneStatus.PLANNED.value,
        "planned_start": req.planned_start,
        "planned_end": req.planned_end,
        "actual_start": None,
        "actual_end": None,
        "source": "manual",
        "progress": 0,
        "created_at": now,
        "updated_at": now,
    })

    return {"id": ms_id, "message": "里程碑已创建"}


@router.put("/{milestone_id}")
async def update_milestone(project_id: str, milestone_id: str, req: MilestoneUpdate):
    """更新里程碑"""
    ms = await records.get(db, project_id, milestone_id)
    if not ms:
        raise HTTPException(404, "里程碑不存在")

    update_data = {}
    for field in ("title", "description", "planned_start", "planned_end", "sort_order", "status"):
        val = getattr(req, field, None)
        if val is not None:
            update_data[field] = val

    if update_data:
        update_data["updated_at"] = now_iso()
        if not await records.update(db, project_id, milestone_id, update_data):
            raise HTTPException(404, "里程碑不存在")

    return {"message": "里程碑已更新"}


@router.delete("/{milestone_id}")
async def delete_milestone(project_id: str, milestone_id: str):
    """删除里程碑"""
    if not await records.remove(db, project_id, milestone_id):
        raise HTTPException(404, "里程碑不存在")
    return {"message": "里程碑已删除"}


@router.post("/generate")
async def generate_milestones(project_id: str, background_tasks: BackgroundTasks):
    """手动触发 AI 重新生成里程碑"""
    project = await project_repo.get_project(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")

    background_tasks.add_task(planning.generate_roadmap, project_id, project["name"],
                              project.get("description", ""), store=db, replace=True)
    return {"message": "正在重新生成 Roadmap，请稍候刷新"}
