"""项目仓库的提交、文件、截图和差异读取。"""
import config
import git_manager as git_runtime
from services import git_file_reader
from services.git_file_reader import _workspace_path
import re
import subprocess as _sp
from pathlib import Path
import asyncio
import logging
from fastapi import APIRouter, HTTPException

from database import db
from git_manager import git_manager
from repositories import projects as project_repo
from services.project_git_workspace import ensure_git_path as _ensure_git_path

logger = logging.getLogger(__name__)
router = APIRouter()




@router.get("/{project_id}/git/tree")
async def get_git_tree(project_id: str):
    """获取项目仓库文件树"""
    project = await project_repo.get_project(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")

    _ensure_git_path(project)
    tree = await git_manager.get_file_tree(project_id)
    current_branch = await git_manager.get_current_branch(project_id)
    tree["current_branch"] = current_branch
    return tree


@router.get("/{project_id}/git/log")
async def get_git_log(project_id: str, limit: int = 20):
    """获取项目 Git 提交日志"""
    project = await project_repo.get_project(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")

    _ensure_git_path(project)
    logs = await git_manager.get_log(project_id, limit)
    return {"commits": logs, "total": len(logs)}


@router.get("/{project_id}/git/commit/{sha}")
async def get_git_commit_detail(project_id: str, sha: str):
    """v0.19.1：单次提交详情 + 每文件 patch"""
    project = await project_repo.get_project(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")
    _ensure_git_path(project)
    # 基本合法性校验：sha 只允许 hex
    if not sha or not all(c in "0123456789abcdefABCDEF" for c in sha) or len(sha) > 40:
        raise HTTPException(400, "非法的 commit sha")
    detail = await git_manager.get_commit_detail(project_id, sha)
    if not detail:
        raise HTTPException(404, "commit 不存在")
    return detail


@router.get("/{project_id}/git/file")
async def get_git_file(project_id: str, path: str, branch: str = None):
    """读取仓库中的文件内容（branch 参数指定从哪个分支读，不影响工作目录）

    路径支持裸文件名解析：如 DefaultEngine.ini → Config/DefaultEngine.ini
    """
    project = await project_repo.get_project(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")

    _ensure_git_path(project)
    resolved = await git_manager.resolve_file_path(project_id, path, branch=branch)
    if not resolved:
        raise HTTPException(404, "文件不存在")
    content = await git_manager.get_file_content(project_id, resolved, branch=branch)
    if content is None:
        raise HTTPException(404, "文件不存在")

    req_path = (path or "").replace("\\", "/").strip().lstrip("/")
    return {
        "path": resolved,
        "content": content,
        "resolved_from": req_path if req_path != resolved else None,
    }


@router.get("/{project_id}/git/file-diff")
async def get_git_file_diff(project_id: str, path: str, branch: str = None):
    """返回指定文件在 feature 分支与 main/master 的 diff，用于时间轴文件点击查看。"""
    project = await project_repo.get_project(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")
    _ensure_git_path(project)

    return await git_file_reader.file_diff(git_manager, project_id, path, branch)


@router.get("/{project_id}/screenshots/{filename}")
async def get_project_screenshot(project_id: str, filename: str):
    """v0.19.x：读取 UE 运行截图（存在项目截图目录，不在 git repo 内）"""
    from fastapi.responses import FileResponse as FR

    # 安全校验：只允许文件名，不允许路径穿越
    if ".." in filename or "/" in filename or "\\" in filename:
        raise HTTPException(400, "非法文件名")
    if not re.match(r"^[\w\-. ]+\.(png|jpg|jpeg|webp|gif)$", filename, re.IGNORECASE):
        raise HTTPException(400, "不支持的文件类型")


    # 优先找 chat_images/ue_screenshots/<pid>/（持久化存储位置）
    base_dir = config.BASE_DIR / "chat_images" / "ue_screenshots"
    if Path(project_id).name != project_id or project_id in (".", ".."):
        raise HTTPException(404, "截图不存在")
    shot_path = _workspace_path(_workspace_path(base_dir, project_id), filename)

    if not shot_path.is_file():
        # 兜底：repo 目录下的 screenshots/（兼容旧路径）
        repo_path = git_runtime.git_manager._repo_path(project_id)
        if repo_path:
            shot_path = _workspace_path(_workspace_path(repo_path, "screenshots"), filename)
    if not shot_path.is_file():
        raise HTTPException(404, "截图不存在")
    return FR(str(shot_path))


@router.get("/{project_id}/git/file-raw")
async def get_git_file_raw(project_id: str, path: str, branch: str = None):
    """读取仓库中的二进制文件（图片等）：先读磁盘工作区，若切了分支磁盘没有则从 git 对象库读取"""
    from fastapi.responses import FileResponse as FR, Response
    project = await project_repo.get_project(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")
    _ensure_git_path(project)
    local_path, data, mime = await git_file_reader.raw_file(git_manager, project_id, path, branch)
    if local_path is not None:
        return FR(str(local_path))
    return Response(content=data, media_type=mime)


@router.get("/{project_id}/git/diff")
async def get_git_diff(project_id: str, commit: str = None):
    """获取 Git diff"""
    project = await project_repo.get_project(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")

    _ensure_git_path(project)
    diff = await git_manager.get_diff(project_id, commit)
    return {"diff": diff}
