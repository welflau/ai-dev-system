"""
AI 自动开发系统 - Roadmap API
提供甘特图 / 时间线所需的里程碑+需求+工单聚合数据
"""
from time_utils import wall_now
from repositories import roadmap as roadmap_repo
from services import roadmap_view
from services.roadmap_view import _parse_iso, _iso, _calc_progress, _build_req_item, _REQ_PHASE_MAP, _TICKET_PHASE_MAP
from fastapi import APIRouter, HTTPException
from repositories import projects as project_repo
from database import db

router = APIRouter(prefix="/api/projects/{project_id}/roadmap", tags=["roadmap"])


@router.get("")
async def get_roadmap(project_id: str):
    """获取里程碑、需求和工单聚合时间轴。"""
    if not await project_repo.project_exists(db, project_id):
        raise HTTPException(404, "项目不存在")
    rows = await roadmap_repo.project_rows(db, project_id)
    return roadmap_view.build(*rows, now=wall_now())
