"""竞品反拆 API"""
import database
from actions.host_operations import server_action
from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional

router = APIRouter(prefix="/api/competitor-analysis", tags=["competitor"])


class CompetitorRequest(BaseModel):
    url: str
    game_name: Optional[str] = ""
    focus: Optional[str] = "全面分析"
    project_id: Optional[str] = ""


@router.post("")
async def analyze_competitor(req: CompetitorRequest):
    """触发竞品反拆分析，结果自动入 planning_knowledge"""
    action = server_action("competitor_analysis")
    result = await action.run({
        "url": req.url,
        "game_name": req.game_name or "",
        "focus": req.focus or "全面分析",
        "project_id": req.project_id or "",
    })
    if result.success:
        return result.data
    else:
        from fastapi import HTTPException
        raise HTTPException(400, result.error or "分析失败")


@router.get("/list")
async def list_competitor_reports():
    """列出已存入知识库的竞品报告"""
    from repositories.knowledge import competitor_reports
    rows = await competitor_reports(database.db)
    return {"reports": [dict(r) for r in rows]}
