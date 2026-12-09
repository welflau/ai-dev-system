"""
AI 自动开发系统 - 工单 API
"""
from . import checkpoints, recovery, subtasks, history, comments, trash
from ticket_stages import stage_is_ready, stage_is_running
from .reads import register_boards, register_progress
from services import ticket_detail, ticket_operator_actions
from services.ticket_detail import _synthetic_output_artifacts
from services.ticket_operator_actions import _format_restore_message
from optional_effects import best_effort
import git_manager
import database
from services import ticket_gate, ticket_restore, ticket_start, video_gate_decision
from services.ticket_gate import (
    _posix_rel, _gate_matches_ticket, _gate_paths, _paths_have_video_clip, _gate_fits_status,
    collect_ticket_output_files, _parse_ticket_result, _normalize_pending_gate,
)
from services import ticket_progress
from services.ticket_progress import compute_ticket_action_progress
import json
import logging
from typing import List
from fastapi import APIRouter, HTTPException, BackgroundTasks, Body
from services.media_previews import annotate_media_previews
from services import operator_transitions, ticket_views, rejection
from repositories import ticket_rejection, direct_tickets, requirements as requirement_repo, subtasks as subtask_repo
from services import direct_ticket_create
from runtime_facade import get_orchestrator
import asyncio
from repositories import ticket_comments, ticket_timeline as timeline_repo
from services import ticket_revert_plan, ticket_rollback, ticket_operation_log
from services import timeline_links, ticket_timeline
from services.ticket_timeline import _classify_tier, _promote_in_flight_steps
from services.ticket_views import _classify_board_column
from repositories import ticket_logs as ticket_logs_repo
from repositories import artifacts as artifact_repo
from repositories import conversations as conversation_repo
from repositories import ticket_commands as command_repo
from repositories import tickets as ticket_repo
from repositories import projects as project_repo
from api.event_streams import scoped_router, project_events as project_events, ticket_events as ticket_events
from database import db
from models import (
    TicketStatus,
    TicketUpdate,
    TicketRejectRequest,
    DirectTicketCreate,
    validate_ticket_transition,
    STATUS_LABELS,
    BOARD_COLUMNS,
)
from utils import generate_id, now_iso

logger = logging.getLogger("api.tickets")
from events import event_manager

router = APIRouter(tags=["tickets"])


def _get_store():
    return db


trash.register(router, _get_store)

# 后台任务面板「停止」可取消的在途状态（不含人审 *_ready，避免误关确认卡）
_STOPPABLE_TICKET_STATUSES = (
    "pending", "queued", "todo",
    "running", "in_progress", "executing",
    "waiting_subtasks",
)


def ticket_status_is_stoppable(status: str) -> bool:
    """pending / in_progress / director_visual_in_progress 可停；人审 *_ready 不停。"""
    s = (status or "").strip()
    return s in _STOPPABLE_TICKET_STATUSES or stage_is_running(s)


async def load_ticket_pending_gate(project_id: str, ticket_id: str, ticket=None):
    # 旧入口按调用时的数据库单例解析，独立使用服务的调用方可以显式传入 store。
    return await ticket_gate.load_ticket_pending_gate(database.db, project_id, ticket_id, ticket)


async def _abort_ticket_runtime(ticket_id: str) -> int:
    """释放编排占用并杀掉该工单在途 CLI（codebuddy 进程树）。"""
    try:
        from orchestrator import orchestrator
        orchestrator._release_ticket(ticket_id)
    except Exception:
        pass
    try:
        from llm_client import abort_ticket_cli
        return int(await abort_ticket_cli(ticket_id) or 0)
    except Exception as e:
        logger.warning("终止工单 CLI 失败 %s: %s", (ticket_id or "")[:12], e)
        return 0


async def _publish_ticket_cancelled(project_id: str, ticket_id: str, old_status: str) -> None:
    if not project_id:
        return
    with best_effort("ticket_status_changed: cancelled"):
        await event_manager.publish_to_project(
            project_id,
            "ticket_status_changed",
            {"ticket_id": ticket_id, "from": old_status, "to": "cancelled", "agent": "Operator"},
        )


async def _cancel_ticket_status_only(row: dict, message: str = "工单已取消") -> bool:
    log = await operator_transitions.begin_cancel(db, row, message)
    if log is None:
        return False
    await _abort_ticket_runtime(row["id"])
    await operator_transitions.announce_operation(db, row["project_id"], log)
    await _publish_ticket_cancelled(row["project_id"], row["id"], row["status"])
    return True


# ==================== 工单 CRUD ====================


@router.get("/api/projects/{project_id}/tickets")
async def list_tickets(
    project_id: str,
    status: str = None,
    module: str = None,
    requirement_id: str = None,
):
    """获取工单列表（支持筛选）"""
    return await ticket_views.list_tickets(db, project_id, status, module, requirement_id)


@router.get("/api/projects/{project_id}/tickets/{ticket_id}")
async def get_ticket(project_id: str, ticket_id: str, readonly: bool = False):
    """获取工单详情"""
    ticket = await ticket_repo.get_for_project(db, ticket_id=ticket_id, project_id=project_id)
    if not ticket:
        raise HTTPException(404, "工单不存在")

    if readonly:
        return await ticket_detail.detail(db, project_id, ticket_id, ticket, load_ticket_pending_gate, finalize=False)
    return await ticket_detail.detail(db, project_id, ticket_id, ticket, load_ticket_pending_gate)


get_ticket_current_action, get_tickets_current_actions = register_progress(router, lambda: db)


@router.put("/api/projects/{project_id}/tickets/{ticket_id}")
async def update_ticket(project_id: str, ticket_id: str, req: TicketUpdate):
    """更新工单基本信息"""
    fields = req.model_dump(exclude_unset=True, exclude_none=True)
    if fields:
        if "use_aigc" in fields:
            fields["use_aigc"] = int(fields["use_aigc"])
        if not await ticket_repo.edit_basics(db, project_id, ticket_id, fields, now_iso()):
            raise HTTPException(404, "工单不存在")
    return await get_ticket(project_id, ticket_id)


@router.delete("/api/projects/{project_id}/tickets/{ticket_id}")
async def cancel_ticket(
    project_id: str,
    ticket_id: str,
    revert: bool = False,
):
    """取消工单。

    revert=true 时优先 Checkpoint 还原到 ticket_start；无快照则 Git 路径级回滚。
    默认 revert=false，仅改状态。
    """
    existing = await ticket_repo.get_for_project(db, ticket_id=ticket_id, project_id=project_id)
    if not existing:
        raise HTTPException(404, "工单不存在")

    return await ticket_operator_actions.cancel(
        db, project_id, ticket_id, existing, revert, abort=_abort_ticket_runtime,
        announce=_publish_ticket_cancelled, restore=_revert_ticket_changes, write_log=_log_ticket,
    )


(
    run_checkpoint_gc, list_ticket_checkpoints, get_ticket_checkpoint,
    restore_ticket_checkpoint, revert_preview,
) = checkpoints.register(
    router,
    build_plan=lambda pid, tid: _build_ticket_revert_plan(pid, tid),
    audit=lambda *args, **kwargs: _log_ticket(*args, **kwargs),
    get_store=_get_store,
)


async def _build_ticket_revert_plan(project_id: str, ticket_id: str) -> dict:
    return await ticket_revert_plan.build(db, project_id, ticket_id)


async def _revert_ticket_changes(project_id: str, ticket_id: str, ticket_row: dict) -> dict:
    return await ticket_rollback.revert(db, _build_ticket_revert_plan, project_id, ticket_id, ticket_row)


# ==================== 直接创建独立工单 ====================

_VALID_START_STATUSES = direct_ticket_create.VALID_STARTS
_STANDALONE_REQ_TITLE = direct_tickets.BUCKET_TITLE


async def _get_or_create_standalone_req(project_id: str) -> str:
    return await direct_tickets.ensure_bucket(db, project_id)


@router.post("/api/projects/{project_id}/tickets/cancel-active")
async def cancel_active_tickets(project_id: str):
    """取消该项目排队中 / 执行中的工单（不回滚代码）。

    给全局后台任务面板「全部停止」用：列表只展示最早 10 条 pending，
    这里按项目把同类在途工单一并停掉，避免点十次还漏四十条。
    """
    project = await project_repo.identity_and_name(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")
    rows = await ticket_repo.active_for_stop(db, project_id, _STOPPABLE_TICKET_STATUSES)
    cancelled = 0
    for row in rows:
        try:
            if await _cancel_ticket_status_only(row, message="后台任务面板停止：工单已取消（未回滚代码）"):
                cancelled += 1
        except Exception as e:
            logger.warning("cancel-active 跳过 %s: %s", row.get("id"), e)
    return {
        "ok": True,
        "project_id": project_id,
        "project_name": project.get("name") or "",
        "cancelled": cancelled,
    }


@router.post("/api/projects/{project_id}/tickets/create-direct")
async def create_direct_ticket(project_id: str, req: DirectTicketCreate):
    """直接创建独立工单（不经过需求拆单，挂在独立工单桶需求下）。"""
    if not await project_repo.project_exists(db, project_id):
        raise HTTPException(404, "项目不存在")

    try:
        ticket_id, standalone_req_id, start_status = await direct_ticket_create.create(db, project_id, req)
    except direct_tickets.DraftAlreadyHandled:
        raise HTTPException(409, "这张建单草稿已处理，请刷新")
    if req.auto_start and start_status != "pending":
        try:
            asyncio.create_task(get_orchestrator().process_ticket(project_id, ticket_id))
        except Exception:
            logger.warning("工单 %s 已创建，无法立即调度", ticket_id, exc_info=True)
    asyncio.create_task(_post_create_layer_hooks(
        project_id=project_id, ticket_id=ticket_id, title=req.title.strip(),
        description=req.description.strip(), start_from=start_status,
    ))
    # SSE 通知看板刷新
    await event_manager.publish_to_project(project_id, "ticket_created", {
        "ticket_id": ticket_id,
        "requirement_id": standalone_req_id,
        "title": req.title,
        "status": start_status,
    })

    return {
        "ticket_id": ticket_id,
        "requirement_id": standalone_req_id,
        "status": start_status,
        "message": f"工单「{req.title}」已创建",
    }


# ==================== 工单操作 ====================


@router.patch("/api/projects/{project_id}/tickets/{ticket_id}/status")
async def update_ticket_status(project_id: str, ticket_id: str, body: dict):
    """手动更新工单状态（前端下拉选择触发）"""
    new_status = body.get("status")
    if not new_status:
        raise HTTPException(400, "缺少 status 字段")

    try:
        TicketStatus(new_status)
    except ValueError:
        raise HTTPException(400, f"无效的状态值: {new_status}")

    existing = await ticket_repo.get_for_project(db, ticket_id=ticket_id, project_id=project_id)
    if not existing:
        raise HTTPException(404, "工单不存在")

    updated = await ticket_operator_actions.set_status(db, project_id, ticket_id, existing, new_status)
    if new_status == "blocked" and existing["status"].endswith("_in_progress"):
        await _abort_ticket_runtime(ticket_id)
    return updated


@router.post("/api/projects/{project_id}/tickets/{ticket_id}/start")
async def start_ticket(project_id: str, ticket_id: str, background_tasks: BackgroundTasks):
    """启动工单（触发 Agent 流转）"""
    existing = await ticket_repo.get_for_project(db, ticket_id=ticket_id, project_id=project_id)
    if not existing:
        raise HTTPException(404, "工单不存在")

    if existing["status"] != TicketStatus.PENDING.value:
        raise HTTPException(400, f"当前状态「{existing['status']}」不允许启动")

    # 后台启动 Agent 流转
    from orchestrator import orchestrator
    background_tasks.add_task(orchestrator.process_ticket, project_id, ticket_id)

    return {"message": "工单已启动", "ticket_id": ticket_id}


async def _collect_downstream(project_id: str, ticket_id: str) -> List[dict]:
    return await ticket_rejection.downstream(db, project_id, ticket_id)


@router.get("/api/projects/{project_id}/tickets/{ticket_id}/downstream")
async def ticket_downstream(project_id: str, ticket_id: str):
    """查询某工单的下游依赖工单（供打回前弹确认框展示级联范围）。"""
    exists = await ticket_repo.identity_for_project(db, ticket_id, project_id)
    if not exists:
        raise HTTPException(404, "工单不存在")
    downstream = await _collect_downstream(project_id, ticket_id)
    return {
        "tickets": [
            {"id": t["id"], "title": t["title"], "status": t["status"]}
            for t in downstream
        ]
    }


@router.post("/api/projects/{project_id}/tickets/{ticket_id}/reject")
async def reject_ticket(project_id: str, ticket_id: str, req: TicketRejectRequest):
    """打回工单

    - development_done → acceptance_rejected（验收打回，触发 rework 返工）
    - testing_in_progress → testing_failed（测试打回，触发 fix_issues）
    - deployed → acceptance_rejected（人工复查打回，重新走 验收→部署）
    """
    existing = await ticket_repo.get_for_project(db, ticket_id=ticket_id, project_id=project_id)
    if not existing:
        raise HTTPException(404, "工单不存在")

    allowed_reject_from = [
        TicketStatus.DEVELOPMENT_DONE.value,
        TicketStatus.TESTING_IN_PROGRESS.value,
        TicketStatus.DEPLOYED.value,
    ]
    if existing["status"] not in allowed_reject_from:
        raise HTTPException(400, f"当前状态「{existing['status']}」不允许打回")

    response = await rejection.reject(db, existing, req.reason, req.source, req.cascade)
    if response is None:
        raise HTTPException(409, "工单状态或执行批次已变化，请刷新后重试")
    return response


@router.post("/api/projects/{project_id}/tickets/{ticket_id}/diagnose")
async def diagnose_ticket(project_id: str, ticket_id: str, background_tasks: BackgroundTasks):
    """手动触发/重新触发诊断。结果异步写回 tickets.diagnosis。"""
    existing = await ticket_repo.get_for_project(db, ticket_id=ticket_id, project_id=project_id)
    if not existing:
        raise HTTPException(404, "工单不存在")

    # 从最近一条 error 日志提取 agent/action/error，供诊断使用
    # 若该 ticket 从未产出 error（手动诊断健康工单），也能跑，传空 error
    latest_err = await ticket_logs_repo.latest_error(db, project_id, ticket_id)
    agent_name = "?"
    action_name = "?"
    error_msg = ""
    blocked_from = existing["status"]
    if latest_err:
        agent_name = latest_err.get("agent_type") or "?"
        try:
            det = json.loads(latest_err.get("detail") or "{}")
            action_name = det.get("action") or latest_err.get("action") or "?"
            error_msg = det.get("error") or det.get("message") or ""
        except Exception:
            action_name = latest_err.get("action") or "?"
        blocked_from = latest_err.get("from_status") or blocked_from

    from orchestrator import orchestrator
    background_tasks.add_task(
        orchestrator._diagnose_blocked_ticket,
        project_id=project_id,
        ticket_id=ticket_id,
        current_ticket=dict(existing),
        agent_name=agent_name,
        action=action_name,
        error_msg=error_msg,
        blocked_from_status=blocked_from,
    )
    return {"message": "诊断已触发，结果将异步写入 tickets.diagnosis"}


async def _ticket_sop_stages(project_id: str, ticket_type: str | None):
    traits = await project_repo.get_traits(db, project_id)
    from sop.loader import compose_sop
    return compose_sop(traits=traits, ticket_type=ticket_type).get("stages", [])


async def _last_blocked_from(ticket_id: str) -> str | None:
    return await ticket_logs_repo.previous_status(db, ticket_id, "blocked")


(
    get_unblock_targets, unblock_ticket,
    get_restore_cancelled_targets, restore_cancelled_ticket,
) = recovery.register(
    router,
    blocked_origin=lambda tid: _last_blocked_from(tid),
    cancelled_origin=lambda tid: _last_cancelled_from(tid),
    allow_restore=lambda status, stages: _status_allowed_for_restore(status, stages),
    read_stages=lambda pid, kind: _ticket_sop_stages(pid, kind),
    get_store=_get_store,
)


async def _last_cancelled_from(ticket_id: str) -> str | None:
    return await ticket_logs_repo.previous_status(db, ticket_id, "cancelled")


def _status_allowed_for_restore(status: str, stages: list) -> bool:
    s = (status or "").strip()
    if not s or s in ("cancelled", "blocked", "deployed"):
        return False
    if s in STATUS_LABELS or s in {x.value for x in TicketStatus}:
        return True
    from sop.status_repair import _ids_and_triggers
    _, triggers, successes = _ids_and_triggers(stages)
    return s in triggers or s in successes or stage_is_ready(s)


# ==================== 子任务 ====================


list_subtasks, update_subtask = subtasks.register(router, get_store=_get_store)


# ==================== 看板 ====================


get_board, get_board_by_module = register_boards(router, lambda: db)


# ==================== 日志 ====================


(
    get_project_logs, get_ticket_logs, get_ticket_command_logs,
    get_command_log, get_ticket_timeline,
) = history.register_logs(router, get_store=_get_store)


# ==================== 统一时间轴 + 评论 ====================

async def _annotate_timeline_stages(ticket_id: str, items: list):
    return ticket_timeline.stages(await timeline_repo.context(db, ticket_id), ticket_id, items)


async def _annotate_chat_anchors(ticket_id: str, items: list):
    return await timeline_links.chat_anchors(db, ticket_id, items)


async def _annotate_task_refs(ticket_id: str, items: list):
    return await timeline_links.command_refs(db, ticket_id, items)


async def _annotate_pending_gate_files(ticket_id: str, items: list):
    return await ticket_timeline.gate_files(db, await timeline_repo.context(db, ticket_id), ticket_id, items)


async def _annotate_media_previews(ticket_id: str, items: list) -> list:
    return await annotate_media_previews(db, ticket_id, items)


add_ticket_comment, delete_ticket_comment = comments.register(
    router,
    get_store=_get_store,
    get_events=lambda: event_manager,
)


(
    get_requirement_logs, get_project_stats, get_ticket_llm_logs,
    get_requirement_llm_logs, get_ticket_artifacts, get_requirement_artifacts,
) = history.register_reports(router, get_store=_get_store)


# ==================== 统计 ====================


# ==================== LLM 会话日志 ====================


# ==================== 产出文件 ====================


router.include_router(scoped_router)


# ==================== 内部方法 ====================


async def _post_create_layer_hooks(
    project_id: str,
    ticket_id: str,
    title: str,
    description: str,
    start_from: str,
) -> None:
    await ticket_start.after_create(db, project_id, ticket_id, title, description, start_from)


async def _log_ticket(
    project_id: str,
    requirement_id: str,
    ticket_id: str,
    agent_type: str,
    action: str,
    from_status: str,
    to_status: str,
    message: str,
    level: str = "info",
):
    await ticket_operation_log.record(db, event_manager, project_id, requirement_id, ticket_id, agent_type,
                                      action, from_status, to_status, message, level)


# ==================== 执行命令 (配置 Tab) ====================


get_ticket_commands, get_requirement_commands, get_ticket_graph = history.register_commands(
    router,
    get_store=_get_store,
)


@router.post("/api/tickets/{ticket_id}/video-gate")
async def resolve_director_video_gate(ticket_id: str, body: dict = Body(...)):
    """确认或打回 Director 人审节点（``*_ready`` → ``*_done`` / 打回后重跑本 skill）。"""
    action = str(body.get("action") or "").strip().lower()
    if action not in ("confirm", "reject", "finish_trial"):
        raise HTTPException(400, "action 必须是 confirm、reject 或 finish_trial")
    ticket = await ticket_repo.get_by_id(db, ticket_id)
    if not ticket:
        raise HTTPException(404, "工单不存在")
    current = str(ticket["status"] or "")
    if not stage_is_ready(current):
        raise HTTPException(400, f"当前状态不是待确认（{current}）")
    reason = str(body.get("reason") or "").strip()
    if action == "reject" and not reason:
        raise HTTPException(400, "打回必须填写原因")
    try:
        note = str(body.get("recovery_note") or "").strip()[:1000]
        result = await video_gate_decision.resolve(db, ticket, action, reason, str(body.get("message_id") or "").strip(),
                                                   **({"recovery_note": note} if note else {}))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if result is None:
        raise HTTPException(409, "确认卡或工单状态已变化，请刷新后重试")
    return result
