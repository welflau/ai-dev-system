"""研发效率统计 API"""
from fastapi import APIRouter, HTTPException
from database import db
from services.efficiency import project_report

router = APIRouter(prefix="/api/projects/{project_id}/efficiency", tags=["efficiency"])


@router.get("")
async def get_efficiency(project_id: str):
    """项目研发效率统计"""
    report = await project_report(db, project_id)
    if report is None:
        raise HTTPException(404, "项目不存在")
    return report
