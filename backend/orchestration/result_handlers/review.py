"""代码审查结果：提交当前批次后才触发下游操作。"""
import json
from typing import Optional

from models import TicketStatus
from orchestration.result_handlers.context import ResultContext
from orchestration.result_handlers.content_stage import finish
from repositories.artifacts import StageArtifact


async def handle_review(ctx: ResultContext) -> Optional[str]:
    """ReviewAgent：代码审查，状态写成 review_passed（低分只记 warning）。返回新状态。"""
    ticket = ctx.ticket
    result = ctx.result
    result_json = ctx.result_json
    git_result = ctx.git_result

    # 代码审查阶段结果（新增：独立于 TestAgent 的盲审修复）
    new_status = TicketStatus.REVIEW_PASSED.value
    score = result.get("score", 7)
    issues = result.get("issues", []) or []
    suggestions = result.get("suggestions", []) or []
    sop_cfg = ticket.get("_sop_config") or {}  # 可能为空
    pass_score = sop_cfg.get("pass_score", 7)

    # 低分只记 warning，不阻塞（block_on_low_score=false 默认）
    try:
        score_num = float(score)
    except (TypeError, ValueError):
        score_num = 7.0
    log_level = "warning" if score_num < pass_score else "info"
    issues_summary = ("; ".join(str(i) for i in issues[:3]) if issues else "无")[:300]
    await finish(
        ctx, new_status, f"代码审查完成 {score}/10 → {'低于通过分 (warning)' if log_level == 'warning' else '通过'}"
        f" | 问题: {issues_summary}",
        action="code_review",
        level=log_level,
        detail={
            "score": score,
            "issues": issues[:5],
            "suggestions": suggestions[:5],
            "pass_score": pass_score,
            "git_commit": git_result.get("commit_hash") if git_result else None,
        },
        artifact=StageArtifact("code_review", f"代码审查 - {ticket['title']}", result_json,
                           json.dumps({"git": git_result, "score": score} if git_result else {"score": score})),
    )

    return new_status
