"""将数据库记录与部署目录、Git 分支和当前预览进程对齐。"""
import logging
from pathlib import Path

from git_manager import git_manager
from repositories import environments, projects

logger = logging.getLogger("api")


async def _branch_state(store, project_id, kind, path, branch):
    if not path or not Path(path).exists():
        return branch, "", ""
    try:
        actual = await git_manager.get_branch_at_path(path)
    except Exception as exc:
        logger.debug("无法读取 %s 分支: %s", path, exc)
        return branch, "", ""
    if not actual or actual == branch:
        return branch, actual, ""
    if kind == "dev":
        await environments.record_branch(store, project_id, kind, actual)
        return actual, actual, f"DB 分支已更新为当前 HEAD: {actual}"
    if not branch:
        return branch, actual, ""
    try:
        rc, out, _ = await git_manager._run_git(path, "status", "--porcelain")
        clean = rc == 0 and not out.strip()
    except Exception as exc:
        logger.debug("无法确认 %s 工作树干净: %s", path, exc)
        clean = False
    if not clean:
        return branch, actual, f"目录有未提交改动，跳过自动切换（当前: {actual}，应为: {branch}）"
    try:
        rc, _, err = await git_manager._run_git(path, "checkout", branch)
        if rc == 0:
            logger.info("环境 %s 自动对齐分支 → %s (path=%s)", kind, branch, path)
            return branch, branch, f"目录已自动切回 {branch}"
        logger.warning("环境 %s checkout 失败: %s", kind, err)
        return branch, actual, f"自动切换失败: {err[:100]}"
    except Exception as exc:
        logger.warning("环境 %s checkout 异常: %s", kind, exc)
        return branch, actual, f"切换异常: {exc}"


async def project_environments(store, project_id, preview_servers):
    if not await projects.project_exists(store, project_id):
        return None
    records = await environments.for_project(store, project_id)
    result = []
    for kind in ("dev", "test", "prod"):
        env = records.get(kind, {})
        path = env.get("deploy_path", "")
        static = bool(path and Path(path).is_dir() and (
            (Path(path) / "dist" / "index.html").is_file() or (Path(path) / "index.html").is_file()))
        running = (project_id, kind) in preview_servers or (env.get("status") == "running" and static)
        if env.get("status") == "running" and not running:
            await environments.mark_inactive(store, project_id, kind)
        branch, actual, note = await _branch_state(store, project_id, kind, path, env.get("branch", ""))
        result.append({
            "env_type": kind, "branch": branch, "current_branch": actual, "deploy_path": path,
            "port": env.get("port"), "status": "running" if running else "inactive",
            "url": env.get("url", ""), "last_commit": env.get("last_commit", ""),
            "last_deployed_at": env.get("last_deployed_at", ""), "branch_sync_note": note,
        })
    return result
