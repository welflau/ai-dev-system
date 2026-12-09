"""仅允许操作员在有本单试片证据的单段测试卡上选择结束测试。"""
import asyncio
from pathlib import Path

from repositories import projects
from video_clip_plan import load_ticket_plan, read_clip_count


def _eligible(repo, ticket, gate, artifacts):
    if not repo:
        return False
    root = Path(repo).resolve()
    tid, pid, slug = ticket["id"], ticket["project_id"], gate["work_slug"]
    expected = f"works/{slug}/video/片段01.mp4"
    if expected not in gate.get("preview_paths", []):
        return False
    try:
        plan = load_ticket_plan(repo, slug, tid, pid)
        if plan.total != 1 or not plan.has_trial():
            return False
        # A stale current-slug or a changed working brief must not close a multi-clip ticket.
        evidence = {}
        for row in artifacts:  # most recent first
            if row.get("project_id") == pid and row.get("ticket_id") == tid:
                evidence.setdefault(row.get("kind"), row)
        for kind in ("video_brief", "clip_trial"):
            row = evidence.get(kind) or {}
            path = (root / (row.get("path") or "")).resolve()
            if not path.is_relative_to(root) or not path.is_file() or not row.get("size_bytes"):
                return False
            if path.stat().st_size != row["size_bytes"]:
                return False
            if kind == "video_brief" and read_clip_count(path, tid, pid) != 1:
                return False
        return True
    except (OSError, ValueError, RuntimeError):
        return False


async def can_finish(store, ticket, gate, artifacts=None):
    if not (ticket.get("type") == "test" and ticket.get("status") == "director_clip_trial_ready"
            and gate and gate.get("_message_id") and gate.get("work_slug")
            and gate.get("ticket_id") == ticket["id"] and gate.get("project_id") == ticket["project_id"]):
        return False
    if artifacts is None:
        from repositories import artifacts as artifact_repo
        artifacts = await artifact_repo.for_ticket(store, ticket["id"])
    repo = await projects.get_repo_path(store, ticket["project_id"])
    return await asyncio.to_thread(_eligible, repo, ticket, gate, artifacts)
