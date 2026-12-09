"""测试与试玩结果：提交当前批次后才触发下游操作。"""
import json
import logging
from typing import Optional

from models import TicketStatus
from orchestration.result_handlers.context import HANDLED, ResultContext
from orchestration.result_handlers.content_stage import finish
from repositories.artifacts import StageArtifact

# 沿用拆分前的 logger 名，现有的日志过滤和采集规则不受影响。
logger = logging.getLogger("orchestrator")


def _screenshots(entries):
    artifacts = []
    for entry in entries:
        url = entry.get("url") if isinstance(entry, dict) else entry
        if not isinstance(url, str) or not url:
            continue
        name = (entry.get("label") if isinstance(entry, dict) else None) or url
        artifacts.append(StageArtifact("screenshot", name, None, json.dumps({"url": url}), path=url))
    return artifacts


async def _h5_playtest(ctx):
    orch, result, action = ctx.orch, ctx.result, ctx.action
    project_id, ticket_id, ticket = ctx.project_id, ctx.ticket_id, ctx.ticket
    r_status = result.get("status")
    errors_list = result.get("errors") or []
    if r_status == "success":
        new_status = await orch._sop_success_status_for(
            project_id, action, default="h5_playtest_passed",
            ticket_type=ticket.get("type"),
        )
        skip = "（运行时跳过）" if result.get("runtime_skipped") else ""
        await finish(
            ctx, new_status, f"H5 试玩通过{skip}（{result.get('duration_ms', 0)}ms）",
            action="complete",
            detail={
                "duration_ms": result.get("duration_ms"),
                "warnings": (result.get("warnings") or [])[:5],
                "screenshots": (result.get("screenshots") or [])[:5],
                "preview_url": result.get("preview_url") or "",
                "has_canvas": result.get("has_canvas"),
                "runtime_skipped": bool(result.get("runtime_skipped")),
                "command": result.get("command"),
                "task_id": result.get("task_id") or "",
            },
        )
        await orch._maybe_openspec_verify(
            project_id, ticket_id, stage_label="h5_playtest",
        )
    else:
        stage = await orch._sop_stage_for(project_id, action, ticket.get("type"))
        new_status = (stage or {}).get("reject_status") or "h5_playtest_failed"
        err_brief = "; ".join(
            f"{e.get('source', '?')}: {(e.get('msg') or '')[:80]}"
            for e in errors_list[:3]
        )
        await finish(
            ctx, new_status, f"H5 试玩失败 · {len(errors_list)} errors · DevAgent.fix_issues 将修复",
            action="reject",
            level="warning",
            detail={
                "errors": errors_list[:10],
                "warnings": (result.get("warnings") or [])[:5],
                "err_brief": err_brief,
                "raw_tail": (result.get("raw_tail") or "")[-4000:],
                "screenshots": (result.get("screenshots") or [])[:5],
                "command": result.get("command"),
                "task_id": result.get("task_id") or "",
            },
        )
    return HANDLED


async def handle_test(ctx: ResultContext) -> Optional[str]:
    """TestAgent：测试，以及 run_h5_playtest。

    run_h5_playtest 在处理器内收尾，其余返回新状态。
    """
    orch = ctx.orch
    db = ctx.db
    project_id = ctx.project_id
    ticket_id = ctx.ticket_id
    ticket = ctx.ticket
    action = ctx.action
    result = ctx.result
    result_json = ctx.result_json
    requirement_id = ctx.requirement_id
    git_result = ctx.git_result

    if action == "run_h5_playtest":
        return await _h5_playtest(ctx)

    # 测试结果（只接受合法状态）
    test_status = result.get("status", "testing_done")
    if test_status not in (TicketStatus.TESTING_DONE.value, TicketStatus.TESTING_FAILED.value):
        test_status = TicketStatus.TESTING_DONE.value

    # run_tests 也被 smoke_test fragment 复用，但它的 success_status 是
    # smoke_test_passed（中间态，后面还有 code_review/acceptance），
    # 不是 testing_done（_HARD_TERMINAL）。写错会让工单提前终结。
    if test_status == TicketStatus.TESTING_DONE.value:
        test_status = await orch._sop_success_status_for(
            project_id, action, default=TicketStatus.TESTING_DONE.value,
            ticket_type=ticket.get("type"),
        )
    new_status = test_status

    # 成功分支要认所有"非失败"状态 —— smoke_test 阶段成功时是
    # smoke_test_passed 而非 testing_done，用 == 判会被误当成失败打回。
    if new_status != TicketStatus.TESTING_FAILED.value:
        shots = _screenshots(result.get("test_result", {}).get("screenshots") or [])
        await finish(
            ctx, new_status, f"测试通过: {result.get('test_result', {}).get('summary', '')}",
            action="complete",
            detail={
                "git_commit": git_result.get("commit_hash") if git_result else None,
                "git_files": git_result.get("files", []) if git_result else [],
                "screenshots": [shot.path for shot in shots[:10]],
            },
            artifact=StageArtifact("test", f"测试报告 - {ticket['title']}", result_json,
                               json.dumps({"git": git_result}) if git_result else None),
            additional_artifacts=shots,
        )
        # Failure Library：测试通过也算历次反思策略奏效
        try:
            from failure_library import failure_library
            await failure_library.mark_resolved(ticket_id)
        except Exception as fl_err:
            logger.warning("FailureLibrary.mark_resolved 失败: %s", fl_err)

        # 测试通过 → 触发后续依赖工单
        await orch._trigger_dependents(project_id, ticket_id)

        # 检查需求下所有工单是否都测试通过（用于需求级统一部署）
        await orch._check_requirement_completion(project_id, requirement_id)

        # 刷新里程碑进度
        try:
            from services.milestone_planning import refresh_all_milestones
            await refresh_all_milestones(project_id, store=db)
        except Exception as ms_err:
            logger.warning("刷新里程碑进度失败(非致命): %s", ms_err)
    else:
        # 测试不通过 → 保存测试产物 + 打回开发
        test_summary = result.get("test_result", {}).get("summary", {})
        pass_rate = test_summary.get("pass_rate", 0) if isinstance(test_summary, dict) else 0
        issues = test_summary.get("issues", []) if isinstance(test_summary, dict) else []

        await finish(
            ctx, new_status, f"测试未通过 (通过率 {pass_rate}%)，打回开发: {'; '.join(issues[:3]) if issues else '详见测试报告'}",
            action="reject",
            detail={
                "pass_rate": pass_rate,
                "issues": issues[:5],
                "git_commit": git_result.get("commit_hash") if git_result else None,
            },
            artifact=StageArtifact("test", f"测试报告(未通过) - {ticket['title']}", result_json,
                               json.dumps({"git": git_result}) if git_result else None),
        )

    return new_status
