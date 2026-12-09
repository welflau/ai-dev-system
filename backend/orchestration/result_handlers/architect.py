"""架构结果通过派单校验后一起提交估时、投票、产物和日志。"""
from time_utils import wall_now
import json
import logging
from datetime import timedelta
from typing import Optional

from models import TicketStatus
from orchestration.result_handlers.context import ResultContext
from orchestration.result_flow import StaleAgentResult
from orchestration.ticket_log import mirror_log
from repositories.architecture_result import complete
from repositories.artifacts import StageArtifact
from repositories.ticket_state import publish_log

logger = logging.getLogger(__name__)


async def handle_architect(ctx: ResultContext) -> Optional[str]:
    """ArchitectAgent：架构设计，状态写成 architecture_done。返回新状态。"""
    orch = ctx.orch
    db = ctx.db
    project_id = ctx.project_id
    ticket_id = ctx.ticket_id
    ticket = ctx.ticket
    agent_name = ctx.agent_name
    result = ctx.result
    result_json = ctx.result_json
    current_status = ctx.current_status
    requirement_id = ctx.requirement_id
    git_result = ctx.git_result

    # 架构完成
    new_status = TicketStatus.ARCHITECTURE_DONE.value
    est_hours = result.get("estimated_hours", 4)
    est_completion = (wall_now() + timedelta(hours=est_hours)).isoformat()

    vote = result.get("_consistency_vote")
    vote_detail = None
    if vote:
        vote_detail = {
            "message": f"🗳️ 架构投票: {vote['n_candidates']} 候选 → 选 #{vote['best_index']}"
                       f"{' (judge fallback)' if vote.get('fallback') else ''} | {vote.get('reasoning', '')[:150]}",
            "consistency_vote": vote,
        }
    detail = {
        "message": f"架构设计完成，预计开发 {est_hours} 小时",
        "estimated_hours": est_hours, "result_summary": str(result.get("architecture", ""))[:500],
        "git_commit": git_result.get("commit_hash") if git_result else None,
        "git_files": git_result.get("files", []) if git_result else [],
    }
    logs = await complete(
        db, pid=project_id, tid=ticket_id, expected=current_status, target=new_status, run=ctx.run_id, agent=agent_name,
        hours=est_hours, due=est_completion, result_json=result_json, vote=vote_detail, detail=detail,
        artifact=StageArtifact("architecture", f"架构设计 - {ticket['title']}", result_json,
                               json.dumps({"git": git_result}) if git_result else None),
    )
    if not logs:
        raise StaleAgentResult
    for log in logs:
        await publish_log(project_id, log)
        payload = json.loads(log["detail"])
        message = payload.pop("message")
        await mirror_log(requirement_id, ticket_id, agent_name, log["action"], log["from_status"], log["to_status"],
                         message, payload)
    await orch._write_phase_comment(
        project_id, ticket_id, agent_name,
        f"✅ 架构设计完成，预计开发 {est_hours} 小时。"
        + (f" 架构摘要：{str(result.get('architecture',''))[:150]}" if result.get("architecture") else ""),
        phase=new_status,
    )

    # 写入 Agent Memory（架构决策记录）
    try:
        arch_summary = str(result.get("architecture", ""))[:300]
        if arch_summary:
            await orch._write_memory(
                project_id=project_id,
                mem_type="decision",
                title=f"架构设计: {ticket['title'][:40]}",
                content=json.dumps({"summary": arch_summary, "ticket_id": ticket_id,
                                    "estimated_hours": est_hours}, ensure_ascii=False),
                agent_type="ArchitectAgent",
                requirement_id=requirement_id,
                ticket_id=ticket_id,
                tags=["architecture", "decision"],
            )
    except Exception:
        logger.warning("架构结果已提交，写决策记忆失败: %s", ticket_id, exc_info=True)

    return new_status
