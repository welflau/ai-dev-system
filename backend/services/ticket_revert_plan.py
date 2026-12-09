"""仅从本项目工单的执行记录与产物生成回滚预览。"""
import json
import logging
import re
from capability_check import _short_ticket_id, get_ticket_change_dir
from repositories import artifacts, projects, ticket_commands
from git_manager import safe_revert_path

logger = logging.getLogger(__name__)


async def build(store, project_id: str, ticket_id: str) -> dict:
    """汇总本工单可回滚的文件路径与 OpenSpec change。"""
    files: set = set()
    commits: list = []

    # 1) ticket_commands.write_file
    cmds = await ticket_commands.revert_evidence(store, project_id, ticket_id)
    for c in cmds or []:
        ctype = c.get("command_type") or ""
        cmd = c.get("command") or ""
        if ctype == "write_file":
            m = re.match(r"^写入文件:\s*(.+)$", cmd.strip())
            if m:
                files.add(m.group(1).strip().replace("\\", "/"))
        elif ctype == "git_commit":
            m = re.search(r"→\s*([0-9a-fA-F]{7,40})\s*$", cmd)
            if m:
                commits.append({"hash": m.group(1), "at": c.get("created_at")})

    # 2) artifacts.metadata.git
    arts = await artifacts.revert_evidence(store, project_id, ticket_id)
    for a in arts or []:
        if a.get("path") and a.get("type") in ("code", "file", None):
            p = str(a["path"]).replace("\\", "/")
            if p and not p.startswith("http"):
                files.add(p)
        meta_raw = a.get("metadata")
        if not meta_raw:
            continue
        try:
            meta = json.loads(meta_raw) if isinstance(meta_raw, str) else meta_raw
        except (TypeError, ValueError):
            continue
        git = meta.get("git") if isinstance(meta, dict) else None
        if not isinstance(git, dict):
            continue
        for fp in (git["files"] if isinstance(git.get("files"), list) else []):
            if isinstance(fp, str):
                files.add(str(fp).replace("\\", "/"))
        if re.fullmatch(r"[0-9a-fA-F]{7,40}", str(git.get("commit_hash") or "")):
            commits.append({"hash": git["commit_hash"], "at": None})

    # 3) OpenSpec change 目录
    openspec_change = None
    openspec_rel = None
    try:
        repo_path = await projects.get_repo_path(store, project_id, missing="")
        if repo_path:
            change_id = _short_ticket_id(ticket_id)
            change_dir = get_ticket_change_dir(repo_path, ticket_id)
            if change_dir.exists():
                openspec_change = change_id
                openspec_rel = f"openspec/changes/{change_id}"
    except (OSError,ValueError):
        logger.debug("无法读取 OpenSpec 目录", exc_info=True)

    # 去重 commits（保序）
    seen_h = set()
    uniq_commits = []
    for c in commits:
        h = c["hash"]
        if h and h not in seen_h:
            seen_h.add(h)
            uniq_commits.append(c)

    file_list = sorted({rel for path in files if (rel := safe_revert_path(path))})
    return {
        "files": file_list,
        "file_count": len(file_list),
        "commits": uniq_commits,
        "openspec_change": openspec_change,
        "openspec_path": openspec_rel,
        "has_changes": bool(file_list or openspec_rel),
    }


async def preview(project_id, ticket_id, existing, git_plan_for):
    # 1) Checkpoint
    try:
        from checkpoint.service import checkpoint_service
        cp_plan = await checkpoint_service.preview_restore_to_start(ticket_id)
        if cp_plan.get("has_checkpoint") and cp_plan.get("file_count", 0) > 0:
            return {
                "ticket_id": ticket_id,
                "status": existing["status"],
                "strategy": "checkpoint",
                "has_changes": True,
                "has_checkpoint": True,
                "checkpoint_id": cp_plan.get("checkpoint_id"),
                "files": cp_plan.get("files") or [],
                "file_count": cp_plan.get("file_count") or 0,
                "to_restore": cp_plan.get("to_restore") or [],
                "to_delete": cp_plan.get("to_delete") or [],
                "openspec_change": None,
                "openspec_path": None,
                "commits": [],
            }
        if cp_plan.get("has_checkpoint"):
            # 有锚点但尚无写文件：仍算 checkpoint 策略（空回滚）
            git_plan = await git_plan_for(project_id, ticket_id)
            if git_plan.get("has_changes"):
                return {
                    "ticket_id": ticket_id,
                    "status": existing["status"],
                    "strategy": "git",
                    "has_checkpoint": True,
                    "checkpoint_id": cp_plan.get("checkpoint_id"),
                    **git_plan,
                }
            return {
                "ticket_id": ticket_id,
                "status": existing["status"],
                "strategy": "checkpoint",
                "has_changes": False,
                "has_checkpoint": True,
                "checkpoint_id": cp_plan.get("checkpoint_id"),
                "files": [],
                "file_count": 0,
                "openspec_change": None,
                "openspec_path": None,
                "commits": [],
            }
    except Exception as e:
        logger.debug("checkpoint preview 失败，回退 Git: %s", e)

    plan = await git_plan_for(project_id, ticket_id)
    return {
        "ticket_id": ticket_id,
        "status": existing["status"],
        "strategy": "git" if plan.get("has_changes") else "none",
        "has_checkpoint": False,
        **plan,
    }
