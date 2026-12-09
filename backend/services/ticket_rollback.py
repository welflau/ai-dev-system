"""取消工单时先检查快照，再按本工单的 Git 计划恢复。"""
import logging

import git_manager
from git_policy import policy_for
from repositories import projects as project_repo

logger = logging.getLogger("api.tickets")


async def revert(db, build_plan, project_id: str, ticket_id: str, ticket_row: dict) -> dict:
    """优先 Checkpoint 还原到 ticket_start；否则 Git 路径级回滚。"""

    project = await project_repo.get_project(db, project_id)
    if project and project.get("git_repo_path"):
        from git_manager import PROJECTS_DIR
        default_path = str(PROJECTS_DIR / project_id)
        if project["git_repo_path"] != default_path:
            git_manager.git_manager.set_project_path(project_id, project["git_repo_path"])

    policy = policy_for(project)
    title = (ticket_row.get("title") or ticket_id)[:40]

    # ── 1) Checkpoint 主路径 ────────────────────────────────
    try:
        from checkpoint.service import checkpoint_service
        cp_prev = await checkpoint_service.preview_restore_to_start(ticket_id)
        if cp_prev.get("has_checkpoint") and cp_prev.get("file_count", 0) > 0:
            result = await checkpoint_service.restore_to_ticket_start(
                project_id, ticket_id,
                commit=policy.commits,
                message=f"[Operator] restore checkpoint (cancel): {title} ({ticket_id[-8:]})",
            )
            result.setdefault("strategy", "checkpoint")
            if not policy.commits:
                result["manual_mode"] = True
            return result
        if cp_prev.get("has_checkpoint") and not cp_prev.get("file_count"):
            plan0 = await build_plan(project_id, ticket_id)
            if not plan0.get("has_changes"):
                return {
                    "ok": True, "strategy": "checkpoint",
                    "checkpoint_id": cp_prev.get("checkpoint_id"),
                    "restored": [], "deleted": [], "files": [], "file_count": 0,
                }
    except Exception as e:
        logger.warning("Checkpoint 还原失败，回退 Git: %s", e, exc_info=True)

    # ── 2) Git 兜底 ─────────────────────────────────────────
    plan = await build_plan(project_id, ticket_id)
    out = {
        "ok": True,
        "strategy": "git",
        "files": plan["files"],
        "restored": [],
        "deleted": [],
        "skipped": [],
        "errors": [],
        "openspec_removed": False,
        "commit_hash": None,
        "base_ref": None,
    }

    if not git_manager.git_manager.repo_exists(project_id):
        out["ok"] = False
        out["errors"].append("仓库不存在，跳过文件回滚")
        return out

    base_ref = None
    if plan["commits"]:
        first = plan["commits"][0]["hash"]
        repo_dir = str(git_manager.git_manager._repo_path(project_id))
        rc, parent, _ = await git_manager.git_manager._run_git(repo_dir, "rev-parse", f"{first}^")
        if rc == 0 and parent:
            base_ref = parent.strip()

    paths = list(plan["files"])
    if plan.get("openspec_path") and plan["openspec_path"] not in paths:
        paths.append(plan["openspec_path"])

    if not paths:
        out["ok"] = True
        return out

    gr = await git_manager.git_manager.revert_paths(
        project_id,
        paths,
        base_ref=base_ref,
        commit=policy.commits,
        message=f"[Operator] revert(cancel): {title} ({ticket_id[-8:]})",
        author="Operator",
    )
    out["restored"] = gr.get("restored") or []
    out["deleted"] = gr.get("deleted") or []
    out["skipped"] = gr.get("skipped") or []
    out["errors"].extend(gr.get("errors") or [])
    out["commit_hash"] = gr.get("commit_hash")
    out["base_ref"] = gr.get("base_ref")
    out["openspec_removed"] = bool(
        plan.get("openspec_path") and (
            plan["openspec_path"] in out["deleted"]
            or plan["openspec_path"] in out["restored"]
        )
    )
    if not policy.commits and (out["restored"] or out["deleted"]):
        out["manual_mode"] = True
    if gr.get("errors") and not (out["restored"] or out["deleted"]):
        out["ok"] = False

    return out
