"""Read text diffs and binary files from the worktree or local refs."""
import asyncio
import logging
import mimetypes
from pathlib import Path
import subprocess as _sp

from fastapi import HTTPException

logger = logging.getLogger(__name__)


def _workspace_path(root, relative):
    try:
        base = Path(root).resolve()
        path = (base / relative).resolve()
    except (OSError, ValueError, RuntimeError):
        raise HTTPException(404, "文件不存在")
    if not path.is_relative_to(base):
        raise HTTPException(404, "文件不存在")
    return path


async def file_diff(git_manager, project_id, path, branch):
    repo_dir = git_manager._repo_path(project_id)
    resolved = await git_manager.resolve_file_path(project_id, path, branch=branch)
    if not resolved:
        # 没解析到时仍用原 path 走旧逻辑（多分支搜索）
        resolved = git_manager._normalize_rel_path(path)

    # 优先按指定 branch 读，否则搜索所有本地分支
    content = await git_manager.get_file_content(project_id, resolved, branch=branch)

    if content is None and not branch:
        # 没有指定 branch 时，遍历本地所有分支寻找文件
        try:
            r = await asyncio.to_thread(_sp.run, ["git", "branch", "--list", "--format=%(refname:short)"],
                        cwd=str(repo_dir), capture_output=True, text=True, timeout=10)
            for br in r.stdout.splitlines():
                br = br.strip()
                if not br:
                    continue
                c = await git_manager.get_file_content(project_id, resolved, branch=br)
                if c is not None:
                    content = c
                    branch = br
                    break
        except (OSError, _sp.SubprocessError, UnicodeError):
            pass

    if content is None:
        # 最后 fallback：直接读磁盘（未提交的文件）
        disk_path = _workspace_path(repo_dir, resolved)
        if disk_path.is_file():
            try:
                content = await asyncio.to_thread(disk_path.read_text, encoding="utf-8", errors="replace")
            except OSError:
                logger.debug("工作区文件不可读", exc_info=True)

    if content is None:
        raise HTTPException(404, "文件不存在（已检查 git 所有分支和磁盘）")

    diff_text = ""
    try:
        base = branch or "HEAD"
        for base_branch in ("main", "master"):
            r = await asyncio.to_thread(_sp.run,
                ["git", "diff", f"{base_branch}...{base}", "--", resolved],
                cwd=str(repo_dir), capture_output=True, text=True, timeout=15,
            )
            if r.returncode == 0 and r.stdout.strip():
                diff_text = r.stdout[:30000]
                break
    except (OSError, _sp.SubprocessError, UnicodeError):
        pass

    return {"path": resolved, "content": content, "diff": diff_text}


async def raw_file(git_manager, project_id, path, branch):
    repo_dir = git_manager._repo_path(project_id)

    # 若传入了绝对路径且位于仓库内，自动转为相对路径
    norm_path = str(path or "").replace("\\", "/")
    repo_posix = str(repo_dir).replace("\\", "/").rstrip("/") + "/"
    if norm_path.lower().startswith(repo_posix.lower()):
        norm_path = norm_path[len(repo_posix):]

    resolved = await git_manager.resolve_file_path(project_id, norm_path, branch=branch)
    if not resolved:
        resolved = norm_path.lstrip("/")
    file_path = _workspace_path(repo_dir, resolved)
    if file_path.is_file():
        return file_path, None, None

    # 磁盘当前分支没有该文件（例如已切到新 feat 分支）：从指定分支或所有本地分支的 git 对象库读取二进制字节
    mime_type, _ = mimetypes.guess_type(resolved)
    media_type = mime_type or "application/octet-stream"
    refs_to_try = [branch] if branch else []
    refs_to_try.extend(["HEAD", "develop", "main", "master"])
    try:
        br_res = await asyncio.to_thread(_sp.run,
            ["git", "for-each-ref", "--format=%(refname:short)", "refs/heads/"],
            cwd=str(repo_dir), capture_output=True, text=True, timeout=5,
        )
        if br_res.returncode == 0:
            for b in br_res.stdout.splitlines():
                b = b.strip()
                if b and b not in refs_to_try:
                    refs_to_try.append(b)
    except (OSError, _sp.SubprocessError, UnicodeError):
        pass

    for ref in refs_to_try:
        if not ref:
            continue
        try:
            r = await asyncio.to_thread(_sp.run,
                ["git", "show", f"{ref}:{resolved}"],
                cwd=str(repo_dir), capture_output=True, timeout=10,
            )
            if r.returncode == 0 and r.stdout:
                return None, r.stdout, media_type
        except (OSError, _sp.SubprocessError, UnicodeError):
            continue

    raise HTTPException(404, "文件不存在")
