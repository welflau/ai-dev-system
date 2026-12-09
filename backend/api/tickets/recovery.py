"""查询并恢复阻塞或取消的工单，保持原有状态检查。"""
from services import ticket_operator_actions
from services import ticket_restore
from services import lightai_pause, lightai_connection
from fastapi import Body, HTTPException
from repositories import tickets as ticket_repo
from models import TicketStatus, STATUS_LABELS


def register(router, *, blocked_origin, cancelled_origin, allow_restore, read_stages, get_store):
    async def paused_ticket(pid, tid):
        ticket = await ticket_repo.get_for_project(get_store(), ticket_id=tid, project_id=pid)
        if not ticket:
            raise HTTPException(404, "工单不存在")
        return ticket

    @router.post("/api/projects/{project_id}/tickets/{ticket_id}/lightai-pause/check")
    async def check_lightai_pause(project_id: str, ticket_id: str, pause_id: str):
        ticket = await paused_ticket(project_id,ticket_id)
        pause = await lightai_pause.current(get_store(), project_id, ticket)
        if not pause or pause["pause_id"] != pause_id:
            raise HTTPException(409,"暂停记录已变化，请刷新")
        return await lightai_connection.check(store=get_store(), project_id=project_id)

    @router.post("/api/projects/{project_id}/tickets/{ticket_id}/lightai-pause/resume")
    async def resume_lightai_pause(project_id: str, ticket_id: str, pause_id: str,
                                   reconciliation: str = Body(default="", embed=True, max_length=500)):
        from runtime_facade import get_orchestrator
        ticket = await paused_ticket(project_id,ticket_id)
        return await lightai_pause.resume(get_store(),project_id,ticket,pause_id,
            await read_stages(project_id,ticket.get("type")),reconciliation=reconciliation,
            notify=get_orchestrator()._publish_ticket_ready)

    @router.get("/api/projects/{project_id}/tickets/{ticket_id}/unblock-targets")
    async def get_unblock_targets(project_id: str, ticket_id: str):
        """解除 blocked 时给前端的 SOP 感知选项。视频项目不会再推荐 architecture_done。"""
        existing = await ticket_repo.get_for_project(get_store(), ticket_id=ticket_id, project_id=project_id)
        if not existing:
            raise HTTPException(404, "工单不存在")
        from sop.status_repair import build_unblock_targets
        pause = await lightai_pause.current(get_store(), project_id, existing)
        if pause:
            return {"targets":[], "default":None, "provider_pause":pause}
        stages = await read_stages(project_id, existing.get("type"))
        blocked_from = await blocked_origin(ticket_id)
        result = {
            "targets": build_unblock_targets(stages, blocked_from, STATUS_LABELS),
            "blocked_from": blocked_from,
        }
        if blocked_from in ("director_clip_trial_in_progress", "director_clip_trial_ready") and existing["status"] == "blocked":
            from services import trial_reuse
            try:
                result["reuse_trial"] = await trial_reuse.describe(get_store(), existing)
            except (ValueError, OSError, RuntimeError):
                pass
        return result

    @router.post("/api/projects/{project_id}/tickets/{ticket_id}/reuse-trial")
    async def reuse_trial(project_id: str, ticket_id: str, source_ticket_id: str):
        from services import trial_reuse
        ticket = await ticket_repo.get_for_project(get_store(), ticket_id=ticket_id, project_id=project_id)
        if not ticket:
            raise HTTPException(404, "工单不存在")
        if await blocked_origin(ticket_id) not in ("director_clip_trial_in_progress", "director_clip_trial_ready"):
            raise HTTPException(409, "只能从阻塞的试片阶段恢复送审")
        try:
            return await trial_reuse.recover(get_store(), ticket, source_ticket_id)
        except (ValueError, OSError) as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post("/api/projects/{project_id}/tickets/{ticket_id}/unblock")
    async def unblock_ticket(project_id: str, ticket_id: str, target_status: str = "pending"):
        """解除 blocked 工单（人工介入后使用）。
        target_status 默认回到 pending 重新跑，也可指定其他状态（如 development_done 跳过未实现的 action）。

        注意：这条 unblock 日志同时是 reject 计数的**清零标记** ——
        orchestrator._reject_count_since_reset() 只数最近一次 unblock 之后的 reject。
        没有它，撞过 max_retries 的工单解除后会立刻被重新判定超限、秒回 blocked。
        """
        existing = await ticket_repo.get_for_project(get_store(), ticket_id=ticket_id, project_id=project_id)
        if not existing:
            raise HTTPException(404, "工单不存在")

        return await ticket_operator_actions.unblock(
            get_store(), project_id, ticket_id, existing, target_status,
            load_stages=read_stages, blocked_from=blocked_origin,
        )

    @router.get("/api/projects/{project_id}/tickets/{ticket_id}/restore-targets")
    async def get_restore_cancelled_targets(project_id: str, ticket_id: str):
        """已取消工单恢复时的 SOP 感知选项。"""
        existing = await ticket_repo.get_for_project(get_store(), ticket_id=ticket_id, project_id=project_id)
        if not existing:
            raise HTTPException(404, "工单不存在")
        if existing["status"] != TicketStatus.CANCELLED.value:
            raise HTTPException(400, f"当前状态「{existing['status']}」不是已取消")
        from sop.status_repair import build_restore_cancelled_targets
        stages = await read_stages(project_id, existing.get("type"))
        cancelled_from = await cancelled_origin(ticket_id)
        return {
            "targets": build_restore_cancelled_targets(stages, cancelled_from, STATUS_LABELS),
            "cancelled_from": cancelled_from,
        }

    @router.post("/api/projects/{project_id}/tickets/{ticket_id}/restore")
    async def restore_cancelled_ticket(
        project_id: str, ticket_id: str, target_status: str = "",
    ):
        """把已取消工单拉回可派单状态并立刻重跑。默认从取消前那个阶段继续。"""
        existing = await ticket_repo.get_for_project(get_store(), ticket_id=ticket_id, project_id=project_id)
        if not existing:
            raise HTTPException(404, "工单不存在")
        if existing["status"] != TicketStatus.CANCELLED.value:
            raise HTTPException(400, f"当前状态「{existing['status']}」不是已取消")

        stages = await read_stages(project_id, existing.get("type"))
        cancelled_from = await cancelled_origin(ticket_id)
        from sop.status_repair import (
            build_restore_cancelled_targets,
            restore_target_from_cancelled_status,
        )
        requested = (target_status or "").strip()
        if not requested:
            requested = restore_target_from_cancelled_status(cancelled_from, stages)
        allowed = {t["status"] for t in build_restore_cancelled_targets(
            stages, cancelled_from, STATUS_LABELS,
        )}
        if requested not in allowed:
            requested = restore_target_from_cancelled_status(cancelled_from, stages)
        if not allow_restore(requested, stages):
            raise HTTPException(400, f"目标状态「{requested}」不可恢复")

        cleared_markers = await ticket_restore.restore(get_store(), existing, requested)
        if cleared_markers is None:
            raise HTTPException(409, "工单状态或执行批次已变化，请刷新后重试")
        return {
            "message": f"工单已恢复 → {STATUS_LABELS.get(requested, requested)}",
            "new_status": requested,
            "cancelled_from": cancelled_from,
            "cleared_image_blocked": cleared_markers,
        }

    return (
        get_unblock_targets,
        unblock_ticket,
        get_restore_cancelled_targets,
        restore_cancelled_ticket,
    )
