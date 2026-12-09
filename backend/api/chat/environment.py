"""聊天后台任务与项目环境路由。"""
from typing import Any, Dict
from fastapi import APIRouter
from pydantic import BaseModel
from services.chat import cli_tasks, environment_services

internal_router = APIRouter(prefix="/api/internal", tags=["internal"])
router = APIRouter()


class _CliTaskEventRequest(BaseModel):
    event_type: str   # cli_task_start / cli_task_line / cli_task_done
    project_id: str = ""
    data: Dict[str, Any] = {}


class _RunBgCommandRequest(BaseModel):
    command: str
    cwd: str = ""
    project_id: str = ""
    title: str = ""
    startup_wait_s: float = 4.0


class _EnvServiceStartRequest(BaseModel):
    command: str
    cwd: str = ""
    title: str = ""
    port: int = 0
    force_restart: bool = False


class _EnvServiceStopRequest(BaseModel):
    task_id: str = ""
    port: int = 0


@internal_router.post("/cli-task-event")
async def cli_task_event(req: _CliTaskEventRequest):
    """MCP run_command 工具通过此接口推 CLI 任务事件。"""
    return await cli_tasks.cli_task_event(req)


@internal_router.post("/run-bg-command")
async def run_bg_command(req: _RunBgCommandRequest):
    """在 ADS 服务端常驻进程内托管启动后台服务/长命令，持续采集 stdout/stderr 并实时推送到后台任务面板。"""
    return await environment_services.run_bg_command(req)


@router.get("/env-services/status")
async def get_project_env_services_status(project_id: str, ports: str = ""):
    """检测存量工程各启动入口端口是否已启动（无论在 ADS 后台任务还是外部终端启动）。"""
    return await environment_services.get_project_env_services_status(project_id, ports)


@router.post("/env-services/start")
async def start_project_env_service(project_id: str, req: _EnvServiceStartRequest):
    """从破冰卡片或环境面板一键在 ADS 后台启动项目服务，并等待端口就绪。"""
    return await environment_services.start_project_env_service(project_id, req)


@router.post("/env-services/stop")
async def stop_project_env_service(project_id: str, req: _EnvServiceStopRequest):
    """停止项目服务进程（Windows 下连同子进程树一并终止以释放端口）。"""
    return await environment_services.stop_project_env_service(project_id, req)
