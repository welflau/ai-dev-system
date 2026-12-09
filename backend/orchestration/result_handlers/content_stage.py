"""本轮内容产物、结果和审计一起提交。已失效的执行批次不能留下副作用。"""
from functools import partial

from orchestration.result_flow import StaleAgentResult
from orchestration.ticket_log import mirror_log
from repositories.artifacts import save_stage_result
from repositories.ticket_state import transition


async def finish(ctx, status, message, *, artifact=None, additional_artifacts=(), detail=None, action=None,
                 level="info", comment=None, completed=False, diagnosis=None):
    action = ctx.action if action is None else action
    accepted = await transition(
        ctx.db, project_id=ctx.project_id, ticket_id=ctx.ticket_id, expected=ctx.current_status, target=status,
        agent=ctx.agent_name, action=action, detail={"message": message, **(detail or {})}, level=level,
        expected_run=ctx.run_id, publish_log=True, event_name=None,
        write_related=partial(save_stage_result, ticket_id=ctx.ticket_id, result_json=ctx.result_json, artifact=artifact,
                              additional_artifacts=additional_artifacts, completed=completed, diagnosis=diagnosis),
    )
    if not accepted:
        raise StaleAgentResult
    await mirror_log(ctx.requirement_id, ctx.ticket_id, ctx.agent_name, action, ctx.current_status, status, message, detail)
    if comment:
        await ctx.orch._write_phase_comment(ctx.project_id, ctx.ticket_id, ctx.agent_name, comment, phase=status)
