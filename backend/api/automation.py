"""
自动化任务 API
"""
import asyncio
import json
import logging
from pathlib import Path
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional

from repositories import automation as tasks
from automation_scheduler import _compute_next_run, run_task
from repositories import projects as project_repo
from database import db
from utils import generate_id, now_iso

logger = logging.getLogger("api.automation")

router = APIRouter(prefix="/api/automation", tags=["automation"])

_TEMPLATES_FILE = Path(__file__).parent.parent / "automation_templates.json"


# ── Schemas ──────────────────────────────────────────────────────────────────

class AutomationTaskCreate(BaseModel):
    project_id: str
    name: str
    description: Optional[str] = None
    prompt: str
    model: str = "auto"
    schedule_type: str = "daily"   # daily | interval | once
    cron_expr: Optional[str] = None
    schedule_label: Optional[str] = None
    valid_from: Optional[str] = None
    valid_until: Optional[str] = None
    enabled: int = 1


class AutomationTaskUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    prompt: Optional[str] = None
    model: Optional[str] = None
    schedule_type: Optional[str] = None
    cron_expr: Optional[str] = None
    schedule_label: Optional[str] = None
    valid_from: Optional[str] = None
    valid_until: Optional[str] = None
    enabled: Optional[int] = None


# ── 工具函数 ──────────────────────────────────────────────────────────────────

def _required(row):
    if row is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return row


# ── Templates ─────────────────────────────────────────────────────────────────

@router.get("/templates")
async def get_templates():
    """获取内置模板列表"""
    try:
        templates = json.loads(_TEMPLATES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        templates = []
    return {"templates": templates}


# ── Tasks CRUD ────────────────────────────────────────────────────────────────

@router.get("/tasks")
async def list_tasks(project_id: Optional[str] = None):
    """获取自动化任务列表"""
    return {"tasks": await tasks.list_tasks(db, project_id)}


@router.post("/tasks", status_code=201)
async def create_task(body: AutomationTaskCreate):
    """创建自动化任务"""
    # 验证项目存在
    if not await project_repo.project_exists(db, body.project_id):
        raise HTTPException(status_code=404, detail="项目不存在")

    # 验证 cron 表达式（非 once 类型必填）
    if body.schedule_type != "once" and not body.cron_expr:
        raise HTTPException(status_code=400, detail="非单次任务需要提供 cron_expr")

    now = now_iso()
    task_id = generate_id("atask")

    # 计算首次执行时间
    next_run_at = None
    if body.schedule_type == "once":
        # 单次任务用 valid_from 或 cron_expr 作为执行时间
        next_run_at = body.valid_from or body.cron_expr
    elif body.cron_expr:
        next_run_at = _compute_next_run(body.cron_expr)

    return await tasks.create(db, {
        **body.model_dump(), "id": task_id, "next_run_at": next_run_at, "created_at": now, "updated_at": now,
    })


@router.get("/tasks/{task_id}")
async def get_task(task_id: str):
    """获取任务详情"""
    return _required(await tasks.task(db, task_id))


@router.put("/tasks/{task_id}")
async def update_task(task_id: str, body: AutomationTaskUpdate):
    """更新任务"""
    _required(await tasks.task(db, task_id))
    updates = body.model_dump(exclude_none=True)
    if not updates:
        raise HTTPException(status_code=400, detail="无更新字段")

    updates["updated_at"] = now_iso()

    # 若更新了 cron_expr，重新计算 next_run_at
    if "cron_expr" in updates and updates.get("cron_expr"):
        updates["next_run_at"] = _compute_next_run(updates["cron_expr"])

    return _required(await tasks.update(db, task_id, updates))


@router.delete("/tasks/{task_id}", status_code=204)
async def delete_task(task_id: str):
    """删除任务（级联删除执行记录）"""
    if not await tasks.delete(db, task_id):
        raise HTTPException(status_code=404, detail="任务不存在")


@router.post("/tasks/{task_id}/enable")
async def enable_task(task_id: str):
    row = _required(await tasks.task(db, task_id))
    updates = {"enabled": 1, "updated_at": now_iso()}
    if row.get("cron_expr"):
        updates["next_run_at"] = _compute_next_run(row["cron_expr"])
    return _required(await tasks.update(db, task_id, updates))


@router.post("/tasks/{task_id}/disable")
async def disable_task(task_id: str):
    return _required(await tasks.update(db, task_id, {"enabled": 0, "updated_at": now_iso()}))


@router.post("/tasks/{task_id}/run-now")
async def run_task_now(task_id: str):
    row = _required(await tasks.task(db, task_id))
    asyncio.create_task(run_task(db, row, triggered_by="manual"))
    return {"message": "已触发执行", "task_id": task_id}


@router.get("/tasks/{task_id}/runs")
async def get_task_runs(task_id: str, limit: int = 20):
    _required(await tasks.task(db, task_id))
    return {"runs": await tasks.history(db, task_id, limit)}


@router.get("/runs")
async def get_recent_runs(project_id: Optional[str] = None, limit: int = 30):
    return {"runs": await tasks.recent_runs(db, project_id, limit)}
