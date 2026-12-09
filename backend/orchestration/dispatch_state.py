"""派单前的状态迁移：只对当前快照生效，提交后才发日志和状态事件。"""
from orchestration.ticket_log import mirror_log
from repositories.ticket_state import transition


async def record(run, *, target, agent, action, message, event, level="info", detail=None,
                 event_fields=None, write_related=None):
    expected = run.current_status or run.ticket["status"]
    changed = await transition(
        run.db, project_id=run.project_id, ticket_id=run.ticket_id, expected=expected,
        expected_run=run.ticket.get("active_run_id"), target=target, agent=agent, action=action,
        detail={"message": message, **(detail or {})}, level=level, write_related=write_related,
        publish_log=True, event_name=event, event_payload={
            "ticket_id": run.ticket_id, "from": expected, "to": target, **(event_fields or {})},
    )
    if changed:
        await mirror_log(run.ticket.get("requirement_id"), run.ticket_id, agent, action, expected, target, message, detail)
    return changed
