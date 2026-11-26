"""项目和全局聊天面板的 CLI 任务只读入口。"""
from fastapi import APIRouter, HTTPException

from services.chat.cli_task_reads import read_task_detail, read_task_list

project_router = APIRouter()
global_router = APIRouter()


async def _detail(owner: str, task_id: str):
    task = await read_task_detail(owner, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return task


@project_router.get("/cli-tasks")
async def list_cli_tasks(project_id: str, session_id: str = ""):
    """列出 CLI 工具任务，优先从 DB 读（含历史），兜底内存。
    传 session_id 时只返回该会话的任务（会话级绑定）。"""
    return {"tasks": await read_task_list(project_id, session_id)}


@project_router.get("/cli-tasks/{task_id}")
async def get_cli_task(project_id: str, task_id: str):
    """获取单个 CLI 工具任务详情，优先内存（有实时输出），兜底 DB"""
    return await _detail(project_id, task_id)


@global_router.get("/cli-tasks")
async def global_list_cli_tasks(session_id: str = ""):
    """全局聊天：列出 CLI 工具任务（DB + 内存）。传 session_id 时按会话过滤。"""
    return {"tasks": await read_task_list("", session_id)}


@global_router.get("/cli-tasks/{task_id}")
async def global_get_cli_task(task_id: str):
    """全局聊天：获取单个 CLI 工具任务详情"""
    return await _detail("", task_id)
