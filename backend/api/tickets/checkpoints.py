"""工单检查点、恢复和回滚预览。"""
from services.ticket_operator_actions import _format_restore_message
from optional_effects import best_effort
import json
from fastapi import HTTPException, Body
from services import ticket_revert_plan
from repositories import tickets as ticket_repo
from repositories import projects as project_repo


def register(router, *, audit, build_plan, get_store):
    @router.post("/api/projects/{project_id}/checkpoints/gc")
    async def run_checkpoint_gc(project_id: str, body: dict = Body(default={})):
        """手动触发 Checkpoint GC（TTL + 孤儿 blob）。project_id 仅作鉴权锚点。"""
        if not await project_repo.project_exists(get_store(), project_id):
            raise HTTPException(404, "项目不存在")
        from checkpoint.service import checkpoint_service
        ttl = int(body.get("ttl_days") or 14)
        keep = int(body.get("keep_active_writes") or 50)
        stats = await checkpoint_service.gc_expired(ttl_days=max(1, ttl), keep_active_writes=max(5, keep))
        return {"ok": True, "project_id": project_id, **stats}

    @router.get("/api/projects/{project_id}/tickets/{ticket_id}/checkpoints")
    async def list_ticket_checkpoints(project_id: str, ticket_id: str):
        existing = await ticket_repo.identity_for_project(get_store(), ticket_id, project_id)
        if not existing:
            raise HTTPException(404, "工单不存在")
        from checkpoint.service import checkpoint_service
        items = await checkpoint_service.list_checkpoints(ticket_id)
        return {"checkpoints": items, "total": len(items)}

    @router.get("/api/projects/{project_id}/tickets/{ticket_id}/checkpoints/{checkpoint_id}")
    async def get_ticket_checkpoint(project_id: str, ticket_id: str, checkpoint_id: str):
        existing = await ticket_repo.identity_for_project(get_store(), ticket_id, project_id)
        if not existing:
            raise HTTPException(404, "工单不存在")
        from checkpoint.service import checkpoint_service
        item = await checkpoint_service.get_checkpoint(checkpoint_id, ticket_id)
        if not item:
            raise HTTPException(404, "checkpoint 不存在")
        return item

    @router.post("/api/projects/{project_id}/tickets/{ticket_id}/checkpoints/{checkpoint_id}/restore")
    async def restore_ticket_checkpoint(
        project_id: str, ticket_id: str, checkpoint_id: str, body: dict = Body(default={}),
    ):
        if not body.get("confirm"):
            raise HTTPException(400, "需要 confirm=true")
        existing = await ticket_repo.get_for_project(get_store(), ticket_id=ticket_id, project_id=project_id)
        if not existing:
            raise HTTPException(404, "工单不存在")
        from checkpoint.service import checkpoint_service
        project = await project_repo.get_project(get_store(), project_id)
        mode = (project or {}).get("mode", "auto")
        result = await checkpoint_service.restore_after_checkpoint(
            project_id, ticket_id, checkpoint_id,
            commit=(mode != "manual"),
            message=f"[Operator] restore checkpoint {checkpoint_id[-8:]} ({ticket_id[-8:]})",
        )
        with best_effort("checkpoint restore log"):
            await audit(
                project_id, existing["requirement_id"], ticket_id,
                "Operator", "checkpoint_restore", existing["status"], existing["status"],
                json.dumps({
                    **{k: result.get(k) for k in (
                        "ok", "strategy", "checkpoint_id", "restored", "deleted",
                        "skipped", "errors", "commit_hash", "file_count",
                    )},
                    "message": _format_restore_message(result),
                }, ensure_ascii=False)[:2000],
                level="warning" if (result.get("errors") or not result.get("ok")) else "info",
            )
        return result

    @router.get("/api/projects/{project_id}/tickets/{ticket_id}/revert-preview")
    async def revert_preview(project_id: str, ticket_id: str):
        """取消前回滚预览：优先 Checkpoint，否则 Git 路径计划。"""
        existing = await ticket_repo.get_for_project(get_store(), ticket_id=ticket_id, project_id=project_id)
        if not existing:
            raise HTTPException(404, "工单不存在")

        return await ticket_revert_plan.preview(project_id, ticket_id, existing, build_plan)

    return (
        run_checkpoint_gc,
        list_ticket_checkpoints,
        get_ticket_checkpoint,
        restore_ticket_checkpoint,
        revert_preview,
    )
