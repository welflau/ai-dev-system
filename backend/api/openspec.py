"""
OpenSpec API — 检测安装状态 + 运行 openspec 命令并流式输出
"""
import asyncio
import json
import logging
import os
import shutil
import sys
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from repositories import projects as project_repo
from database import db
from services import openspec_views

logger = logging.getLogger("api.openspec")

router = APIRouter(prefix="/api/projects/{project_id}/openspec", tags=["openspec"])


class RunCommandRequest(BaseModel):
    command: str   # "install_en" | "install_cn" | "init_en" | "init_cn"
    lang: str = "en"  # "en" | "cn"


# ── 检测工具 ──────────────────────────────────────────────────────────────────

def _check_npm_installed() -> bool:
    return shutil.which("npm") is not None


def _check_openspec_installed(lang: str) -> bool:
    """检测 openspec / openspec-cn 全局命令是否存在。"""
    cmd = "openspec-cn" if lang == "cn" else "openspec"
    return shutil.which(cmd) is not None


def _check_openspec_initialized(repo_path: str) -> bool:
    """检测项目目录是否含有 openspec/ 目录及至少一个文件。"""
    if not repo_path:
        return False
    spec_dir = Path(repo_path) / "openspec"
    if not spec_dir.is_dir():
        return False
    return any(spec_dir.iterdir())


async def _get_project_repo_path(project_id: str) -> str:
    row = await project_repo.find_repo_location(db, project_id)
    if not row:
        raise HTTPException(404, "项目不存在")
    return row.get("git_repo_path") or ""


# ── 接口 ──────────────────────────────────────────────────────────────────────

@router.get("/status")
async def get_openspec_status(project_id: str):
    """返回 openspec 安装状态与初始化状态。"""
    repo_path = await _get_project_repo_path(project_id)

    npm_ok = _check_npm_installed()
    installed_en = _check_openspec_installed("en")
    installed_cn = _check_openspec_installed("cn")
    initialized = _check_openspec_initialized(repo_path)

    return {
        "npm_available": npm_ok,
        "installed_en": installed_en,
        "installed_cn": installed_cn,
        "initialized": initialized,
        "repo_path": repo_path,
        "openspec_dir": str(Path(repo_path) / "openspec") if repo_path else "",
    }


@router.post("/run")
async def run_openspec_command(project_id: str, req: RunCommandRequest):
    """
    运行 openspec 命令，流式返回 stdout/stderr。
    command: "install_en" | "install_cn" | "init_en" | "init_cn"
    """
    repo_path = await _get_project_repo_path(project_id)

    COMMANDS = {
        "install_en": (["npm", "install", "-g", "@fission-ai/openspec@latest"], None),
        "install_cn": (["npm", "install", "-g", "@studyzy/openspec-cn@latest"], None),
        "init_en": (["openspec", "init"], repo_path or None),
        "init_cn": (["openspec-cn", "init"], repo_path or None),
    }

    if req.command not in COMMANDS:
        raise HTTPException(400, f"未知命令: {req.command}")

    cmd_args, cwd = COMMANDS[req.command]

    if req.command.startswith("init") and not repo_path:
        raise HTTPException(400, "项目无本地路径，无法执行初始化")

    # init 命令有交互式 harness 选择器，自动注入 Enter 键序列确认默认选择
    # 默认已选 Claude Code + CodeBuddy，多个 \n 覆盖所有可能的交互提示
    stdin_input = None
    is_init = req.command.startswith("init")
    if is_init:
        stdin_input = b"\n\n\n\n\n"  # 多次 Enter，确认所有交互提示

    return StreamingResponse(
        _stream_command(
            cmd_args, cwd, stdin_input=stdin_input,
            commit_openspec_after=is_init,
        ),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/ticket/{ticket_id}/specs")
async def get_ticket_openspec(project_id: str, ticket_id: str):
    """读取工单的 OpenSpec 内容：proposal/specs/design/tasks + verify 结果。

    返回 openspec/changes/{ticket_id}/ 目录下所有 .md 文件内容，
    以及 openspec_stage（来自 tickets 表）供前端判断验证状态。
    """
    repo_path = await _get_project_repo_path(project_id)
    return await openspec_views.spec(store=db, project_id=project_id, ticket_id=ticket_id, repo=repo_path)


async def _commit_openspec_dir(cwd: str) -> None:
    """openspec init 成功后把 openspec/ 纳入 git 追踪并提交，防止 git clean 误删。"""
    try:
        proc = await asyncio.create_subprocess_shell(
            "git add openspec/ && git diff --cached --quiet || git commit -m \"chore: init openspec config\"",
            cwd=cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        await proc.communicate()
        logger.info("openspec/ 已纳入 git 追踪并提交（cwd=%s）", cwd)
    except Exception as e:
        logger.warning("openspec git commit 失败（非致命）: %s", e)


async def _stream_command(
    cmd_args: list,
    cwd: str | None,
    stdin_input: bytes = None,
    commit_openspec_after: bool = False,
):
    """运行子进程，逐行 yield SSE 事件。

    commit_openspec_after: init 命令成功后自动把 openspec/ 提交进 git，防止 git clean 删除。
    """

    def _sse(event: str, data: dict) -> bytes:
        return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()

    yield _sse("start", {"cmd": " ".join(cmd_args)})

    try:
        # Windows 需要 shell=True 才能找到 npm/openspec（PATH 扩展）
        use_shell = sys.platform == "win32"
        stdin_mode = asyncio.subprocess.PIPE if stdin_input else asyncio.subprocess.DEVNULL

        if use_shell:
            cmd_str = " ".join(cmd_args)
            proc = await asyncio.create_subprocess_shell(
                cmd_str,
                stdin=stdin_mode,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                cwd=cwd,
            )
        else:
            proc = await asyncio.create_subprocess_exec(
                *cmd_args,
                stdin=stdin_mode,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                cwd=cwd,
            )

        # 有 stdin_input 时写入并关闭（模拟 Enter 确认交互提示）
        if stdin_input and proc.stdin:
            try:
                proc.stdin.write(stdin_input)
                await proc.stdin.drain()
                proc.stdin.close()
            except (OSError, RuntimeError):
                pass

        async for raw_line in proc.stdout:
            line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
            if line:
                yield _sse("line", {"text": line})

        rc = await proc.wait()
        yield _sse("done", {"exit_code": rc, "success": rc == 0})

        if rc == 0 and commit_openspec_after and cwd:
            asyncio.create_task(_commit_openspec_dir(cwd))

    except FileNotFoundError as e:
        yield _sse("error", {"message": f"命令未找到: {e}"})
    except Exception as e:
        logger.exception("openspec run error: %s", e)
        yield _sse("error", {"message": str(e)})


@router.get("/ticket/{ticket_id}/spec-versions")
async def get_ticket_spec_versions(project_id: str, ticket_id: str):
    """返回工单的 specs 版本历史（ticket_spec_versions 表 + 文件系统备份）。"""
    repo_path = await _get_project_repo_path(project_id)

    return await openspec_views.versions(db, project_id, ticket_id, repo_path)


@router.get("/project-stats")
async def get_project_openspec_stats(project_id: str):
    """返回项目三层覆盖率统计，供仪表盘展示。"""
    return await openspec_views.stats(db, project_id)
