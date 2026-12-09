"""同批保存架构产物、估时、可选投票和完成审计。"""
from repositories.artifacts import save_stage_result
from repositories.ticket_state import append_log_in_transaction, commit_transition


async def complete(store, *, pid, tid, expected, target, run, agent, hours, due, result_json, artifact, vote, detail):
    logs = []

    async def related(conn, timestamp):
        await save_stage_result(conn, timestamp, ticket_id=tid, result_json=result_json, artifact=artifact)
        await conn.execute("UPDATE tickets SET estimated_hours=?, estimated_completion=? WHERE id=?", (hours, due, tid))
        if vote:
            logs.append(await append_log_in_transaction(
                conn, project_id=pid, ticket_id=tid, expected=None, target=None, agent=agent, action="consistency_vote",
                detail=vote, level="info", timestamp=timestamp,
            ))

    log = await commit_transition(store, project_id=pid, ticket_id=tid, expected=expected, target=target,
                                  expected_run=run, agent=agent, action="complete", detail=detail, write_related=related)
    return [*logs, log] if log else []
