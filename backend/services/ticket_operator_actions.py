"""Coordinate operator transitions, runtime shutdown, rollback and dispatch."""
import asyncio
import json
import logging
from fastapi import HTTPException

from models import TicketStatus, STATUS_LABELS, validate_ticket_transition
from optional_effects import best_effort
from services import operator_transitions

logger = logging.getLogger("api.tickets")


def _format_restore_message(result: dict) -> str:
    """还原结果人可读摘要（主轴展示 / Toast）。"""
    if result.get("ok") is False and not (result.get("restored") or result.get("deleted")):
        return f"还原失败：{result.get('error') or '未知错误'}"
    n = len(result.get("restored") or []) + len(result.get("deleted") or [])
    parts = [f"已还原 {n} 项"]
    sk = len(result.get("skipped") or [])
    er = len(result.get("errors") or [])
    if sk:
        parts.append(f"跳过 {sk}")
    if er:
        parts.append(f"错误 {er}")
    if result.get("commit_hash"):
        parts.append(str(result["commit_hash"])[:8])
    return " · ".join(parts)


def _cancel_message(revert, revert_result):
    msg = "工单已取消"
    if revert:
        rr = revert_result or {}
        strategy = rr.get("strategy") or "git"
        n = len(rr.get("restored") or []) + len(rr.get("deleted") or [])
        if rr.get("openspec_removed"):
            n += 1
        if n:
            msg = f"工单已取消并回滚（{strategy}，{n} 项）"
        else:
            msg = f"工单已取消（{strategy}，无可回滚改动）"
    return msg


async def cancel(db, project_id, ticket_id, existing, revert, *, abort, announce, restore, write_log):
    if existing["status"] == "deployed":
        raise HTTPException(400, "工单已完成或已取消")
    if existing["status"] == "cancelled":
        # 状态已经 cancelled，但仍可能有 CLI 在跑（上次只改了库、没杀进程）
        n = await abort(ticket_id)
        await announce(project_id, ticket_id, "cancelled")
        return {
            "message": "已停止运行中的任务" if n else "工单已取消",
            "reverted": False,
            "killed": n,
        }

    old_status = existing["status"]
    revert_result = None

    log = await operator_transitions.begin_cancel(db, existing, "工单已取消")
    if log is None:
        raise HTTPException(409, "工单状态或执行批次已变化，请刷新后重试")
    await abort(ticket_id)

    if revert:
        try:
            revert_result = await restore(project_id, ticket_id, existing)
        except Exception as e:
            logger.warning("取消工单 revert 失败（仍将取消状态）: %s", e, exc_info=True)
            revert_result = {"ok": False, "error": str(e)}
    msg = _cancel_message(revert, revert_result)
    await operator_transitions.announce_operation(db, project_id, log, msg if revert else None)
    await announce(project_id, ticket_id, old_status)
    if revert and revert_result:
        with best_effort("ticket rollback log"):
            action = "checkpoint_restore" if revert_result.get("strategy") == "checkpoint" else "revert"
            detail_payload = dict(revert_result) if isinstance(revert_result, dict) else {"raw": revert_result}
            if isinstance(detail_payload, dict) and "message" not in detail_payload:
                detail_payload["message"] = _format_restore_message(detail_payload) if action == "checkpoint_restore" else msg
            await write_log(
                project_id, existing["requirement_id"], ticket_id,
                "Operator", action, old_status, "cancelled",
                json.dumps(detail_payload, ensure_ascii=False)[:2000],
                level="info" if revert_result.get("ok", True) else "warning",
            )

    return {
        "message": msg,
        "reverted": bool(revert),
        "revert": revert_result,
    }


async def set_status(db, project_id, ticket_id, existing, new_status):
    from services import lightai_pause
    if new_status not in ("cancelled","trashed","blocked") and await lightai_pause.current(db,project_id,existing):
        raise HTTPException(409,"工作流已暂停；请在工单中测试 Light AI 连接后手动继续")
    old_status = existing["status"]
    if old_status == new_status:
        return {"message": "状态未变", "status": old_status}

    if not validate_ticket_transition(old_status, new_status):
        old_label = STATUS_LABELS.get(old_status, old_status)
        new_label = STATUS_LABELS.get(new_status, new_status)
        raise HTTPException(400, f"不允许从「{old_label}」转换到「{new_label}」")

    if not await operator_transitions.change_status(db, existing, new_status):
        raise HTTPException(409, "工单状态已变化，请刷新后重试")

    # 手动改为 testing_done 或 deployed 时，触发后续依赖工单流转 + 需求完成检查
    if new_status in ("testing_done", "deployed"):
        from orchestrator import orchestrator
        asyncio.create_task(orchestrator._trigger_dependents(project_id, ticket_id))
        asyncio.create_task(orchestrator._check_requirement_completion(
            project_id, existing["requirement_id"]
        ))

    # 如果新状态在流转规则中（如 development_done → 验收），自动触发下一步 Agent
    from orchestrator import orchestrator
    if new_status in orchestrator.transition_rules:
        asyncio.create_task(orchestrator.process_ticket(project_id, ticket_id))

    return {
        "message": "状态已更新",
        "ticket_id": ticket_id,
        "from_status": old_status,
        "to_status": new_status,
        "status_label": STATUS_LABELS.get(new_status, new_status),
    }


async def unblock(db, project_id, ticket_id, existing, target_status, *, load_stages, blocked_from):
    from services import lightai_pause
    if await lightai_pause.current(db,project_id,existing):
        raise HTTPException(409,"请在工单暂停卡中验证 Light AI 连接，再手动继续原阶段")
    if existing["status"] != TicketStatus.BLOCKED.value:
        raise HTTPException(400, f"当前状态「{existing['status']}」不是 blocked，无需解除")

    # 视频/内容 SOP 没有 architecture：把软件默认项改成可派单的 trigger。
    requested = target_status
    stages = []
    try:
        from sop.status_repair import sop_safe_unblock_target
        stages = await load_stages(project_id, existing.get("type"))
        target_status = sop_safe_unblock_target(
            requested, stages, await blocked_from(ticket_id),
        )
        if target_status != requested:
            logger.info(
                "unblock target remapped %s → %s (ticket %s SOP 无对应软件阶段)",
                requested, target_status, ticket_id,
            )
    except Exception as e:
        logger.warning("unblock SOP remap 失败，沿用原目标 %s: %s", requested, e)

    # 插件阶段的派单入口由本项目 SOP 定义，不一定出现在静态软件状态枚举中。
    valid_statuses = {s.value for s in TicketStatus} | {s["trigger_on"] for s in stages if s.get("trigger_on")}
    if target_status not in valid_statuses:
        raise HTTPException(400, f"目标状态「{target_status}」非法")

    # 解除后不应再停在 blocked（否则等于没解除）
    if target_status == TicketStatus.BLOCKED.value:
        raise HTTPException(400, "目标状态不能仍是 blocked")

    # 清零前**实际生效**的 reject 数，写进日志便于回溯「这次给了几次新机会」。
    # 必须跟 orchestrator 用同一套口径：数全部历史会把上几轮 unblock 之前的
    # 也算进来（解除过两次的工单能报出 12 次），而真正把它顶到上限的只有 5 次。
    try:
        from orchestrator import orchestrator
        cleared = await orchestrator._reject_count_since_reset(ticket_id)
    except Exception as e:
        logger.warning("统计 reject 次数失败: %s", e)
        cleared = 0

    remap_note = (
        f"（已从 {requested} 改到当前 SOP 可派单状态）" if requested != target_status else ""
    )
    message = (
        f"工单已从 blocked 解除 → {target_status}{remap_note}"
        + (f"（reject 计数清零，此前累计 {cleared} 次）" if cleared else "")
    )
    if not await operator_transitions.unblock(db, existing, target_status, message):
        raise HTTPException(409, "工单状态已变化，请刷新后重试")

    # 立刻派单，别等 30s 轮询
    try:
        from orchestrator import orchestrator
        await orchestrator._publish_ticket_ready(project_id, ticket_id)
    except Exception as e:
        logger.warning("unblock 后触发派单失败（将由轮询兜底）: %s", e)

    return {
        "message": "工单已解除 blocked",
        "new_status": target_status,
        "requested_status": requested,
        "reject_count_cleared": cleared,
    }
