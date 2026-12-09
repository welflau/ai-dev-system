"""项目分支、远端和推送路由。"""
import events
import re as _re
import json
import github_repos
import logging
from fastapi import APIRouter, HTTPException

from database import db
from git_manager import git_manager
from repositories import projects as project_repo
from services.project_git_workspace import ensure_git_path as _ensure_git_path

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/{project_id}/git/branches")
async def get_git_branches(project_id: str):
    """获取项目 Git 分支列表"""
    branches = await git_manager.list_branches(project_id)
    current = await git_manager.get_current_branch(project_id)
    return {"branches": branches, "current": current}


@router.get("/{project_id}/git/branches/tree")
async def get_git_branches_tree(project_id: str):
    """v0.19.1：分支树形视图数据（含 upstream / ahead-behind / 最后一次提交 / 推测 parent）

    返回：
      {
        "branches": [ {name, upstream, parent, ahead, behind,
                       last_commit_at, last_commit_sha, last_commit_subject, current}, ... ],
        "current": "<当前分支>"
      }
    前端自行依 parent 字段 build 树。
    """
    branches = await git_manager.list_branches_enriched(project_id)
    current = await git_manager.get_current_branch(project_id)
    return {"branches": branches, "current": current}


@router.post("/{project_id}/git/switch-branch")
async def switch_git_branch(project_id: str, body: dict):
    """切换 Git 分支"""
    branch = body.get("branch", "").strip()
    if not branch:
        raise HTTPException(400, "分支名不能为空")
    ok = await git_manager.switch_branch(project_id, branch)
    if not ok:
        raise HTTPException(400, f"切换分支失败: {branch}")
    return {"current": branch}


@router.post("/{project_id}/git/merge")
async def merge_git_branches(project_id: str, body: dict):
    """手动合并分支（如 develop → master）"""
    source = body.get("source", "develop")
    target = body.get("target", "master")
    message = body.get("message", f"merge: {source} → {target}")

    result = await git_manager.merge_branch(project_id, source, target, message)

    if result["success"]:
        # 记录日志
        await events.event_manager.publish_to_project(
            project_id,
            "branch_merged",
            {"source": source, "target": target, "commit": result.get("commit")},
        )

    return result


@router.post("/{project_id}/git/remote")
async def set_git_remote(project_id: str, body: dict):
    """设置项目 Git 远程仓库"""
    project = await project_repo.get_project(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")

    _ensure_git_path(project)

    url = body.get("url", "")
    if not url:
        raise HTTPException(400, "远程仓库 URL 不能为空")

    # 确保仓库已初始化
    if not git_manager.repo_exists(project_id):
        await git_manager.init_repo(project_id, project["name"], project.get("description", ""))

    await git_manager.set_remote(project_id, url)
    await project_repo.set_origin_url(db, project_id, url)

    return {"status": "ok", "remote_url": url}


async def _remotes_response(project_id: str, push_remote: str, db_remotes_raw: str = None) -> dict:
    """从 git 读取 remote 列表；git 为空时从 DB 恢复并写入 git"""
    if git_manager.repo_exists(project_id):
        git_remotes = await git_manager.list_remotes(project_id)
        # git 里没有 remote，但 DB 有记录 → 自动恢复到 git
        if not git_remotes and db_remotes_raw:
            db_list = json.loads(db_remotes_raw or "[]")
            for r in db_list:
                name, url = r.get("name", ""), r.get("url", "")
                if name and url:
                    try:
                        await git_manager.add_remote(project_id, name, url)
                    except Exception:
                        pass
            git_remotes = await git_manager.list_remotes(project_id)
    else:
        git_remotes = []
    remotes = [
        {"name": r["name"], "url": r["url"], "is_push_default": r["name"] == push_remote}
        for r in git_remotes
    ]
    return {"remotes": remotes, "push_remote": push_remote}


@router.get("/{project_id}/git/remotes")
async def list_git_remotes(project_id: str):
    """列出项目所有 Git Remote（含 push 默认标记）"""
    project = await project_repo.get_project(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")

    _ensure_git_path(project)
    push_remote = project.get("git_push_remote") or "origin"
    return await _remotes_response(project_id, push_remote, project.get("git_remotes"))


@router.post("/{project_id}/git/remotes")
async def add_git_remote(project_id: str, body: dict):
    """添加新 Remote"""
    project = await project_repo.get_project(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")

    name = (body.get("name") or "").strip()
    url = (body.get("url") or "").strip()
    if not name:
        raise HTTPException(400, "Remote 名称不能为空")
    if not url:
        raise HTTPException(400, "Remote URL 不能为空")
    if not name.replace("-", "").replace("_", "").isalnum():
        raise HTTPException(400, "Remote 名称只能包含字母、数字、-、_")

    _ensure_git_path(project)

    if not git_manager.repo_exists(project_id):
        await git_manager.init_repo(project_id, project["name"], project.get("description", ""))

    ok = await git_manager.add_remote(project_id, name, url)
    if not ok:
        raise HTTPException(500, f"添加 Remote '{name}' 失败")

    # 同步到 DB git_remotes
    await project_repo.change_remote(db, project_id, name, url)

    push_remote = project.get("git_push_remote") or "origin"
    return await _remotes_response(project_id, push_remote)


@router.delete("/{project_id}/git/remotes/{remote_name}")
async def delete_git_remote(project_id: str, remote_name: str):
    """删除指定 Remote"""
    project = await project_repo.get_project(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")

    push_remote = project.get("git_push_remote") or "origin"

    if remote_name == push_remote:
        raise HTTPException(400, "无法删除当前 Push 默认 Remote，请先将其他 Remote 设为默认")

    _ensure_git_path(project)
    # 用 git 实际数量判断（DB 可能滞后）
    git_remotes_list = await git_manager.list_remotes(project_id) if git_manager.repo_exists(project_id) else []
    if len(git_remotes_list) <= 1:
        raise HTTPException(400, "至少保留一个 Remote，无法删除")

    if git_manager.repo_exists(project_id):
        await git_manager.remove_remote(project_id, remote_name)

    await project_repo.change_remote(db, project_id, remote_name, None)

    return await _remotes_response(project_id, push_remote)


@router.put("/{project_id}/git/push-remote")
async def set_push_remote(project_id: str, body: dict):
    """设置项目的默认 Push Remote"""
    project = await project_repo.get_project(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")

    remote_name = (body.get("remote_name") or "").strip()
    if not remote_name:
        raise HTTPException(400, "remote_name 不能为空")

    # 验证 remote 存在
    _ensure_git_path(project)
    if git_manager.repo_exists(project_id):
        git_remotes = await git_manager.list_remotes(project_id)
        names = [r["name"] for r in git_remotes]
        if names and remote_name not in names:
            raise HTTPException(400, f"Remote '{remote_name}' 不存在，可用: {', '.join(names)}")

    await project_repo.set_push_remote(db, project_id, remote_name)
    git_manager.set_push_remote(project_id, remote_name)
    logger.info("项目 %s 默认 push remote 设为: %s", project_id, remote_name)

    return await _remotes_response(project_id, remote_name)


def _push_fail_http(project_id: str):
    st = git_manager.get_last_push_status(project_id) or {}
    msg = st.get("summary") or "推送失败"
    if st.get("next_step"):
        msg += " " + st["next_step"]
    raise HTTPException(400, msg)


@router.post("/{project_id}/git/push")
async def git_push_now(project_id: str, body: dict = None):
    """用户手动推送（允许推 main）。可选 pull_first=true 先拉取再推。"""
    project = await project_repo.get_project(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")
    _ensure_git_path(project)
    body = body or {}
    if body.get("pull_first"):
        await git_manager.pull(project_id)
    ok = await git_manager.push(project_id, allow_protected=True)
    if not ok:
        _push_fail_http(project_id)
    return {"status": "ok", "pushed": True}


@router.post("/{project_id}/git/ensure-github-and-push")
async def git_ensure_github_and_push(project_id: str):
    """远端不存在或未配置时：创建 GitHub 仓库、设 remote，再推送。"""
    project = await project_repo.get_project(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")
    _ensure_git_path(project)

    url = (project.get("git_remote_url") or "").strip()
    if url:
        await github_repos.ensure_existing_remote(url, project["name"])
        await git_manager.set_remote(project_id, url)
    else:
        safe = _re.sub(r"[^a-zA-Z0-9_\-]", "-", project["name"] or "").strip("-") or "new-project"
        result = await github_repos.create_repository({
            "repo_name": safe,
            "description": project.get("description") or project["name"],
            "private": False,
        })
        if not result["success"]:
            raise HTTPException(400, result.get("error") or "创建 GitHub 仓库失败（请先 gh auth login）")
        url = (result.get("data") or {}).get("clone_url") or (result.get("data") or {}).get("html_url") or ""
        if not url:
            raise HTTPException(400, "GitHub 仓库已创建但未返回 URL")
        await git_manager.set_remote(project_id, url)
        await project_repo.set_origin_url(db, project_id, url)

    ok = await git_manager.push(project_id, allow_protected=True)
    if not ok:
        _push_fail_http(project_id)
    return {"status": "ok", "pushed": True, "remote_url": url}
