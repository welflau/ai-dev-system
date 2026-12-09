"""审批决定只允许从 pending 提交一次；数据库确认后才能放行等待者。"""
import json

from utils import now_iso


async def add(store, rid, tool, inputs, risk, pid, tid, agent):
    await store.insert("permission_requests", {
        "id": rid, "tool_name": tool, "tool_input_json": json.dumps(inputs, ensure_ascii=False),
        "risk_label": risk, "project_id": pid, "ticket_id": tid, "agent_type": agent,
        "status": "pending", "created_at": now_iso(),
    })


async def decide(store, rid, status):
    async with store.transaction() as conn:
        async with conn.execute(
            "UPDATE permission_requests SET status=?, resolved_at=? WHERE id=? AND status='pending'",
            (status, now_iso(), rid),
        ) as update:
            if update.rowcount == 1:
                return True, status
        async with conn.execute("SELECT status FROM permission_requests WHERE id=?", (rid,)) as cur:
            row = await cur.fetchone()
            return False, row["status"] if row else None


async def pending(store):
    return await store.fetch_all(
        "SELECT id, tool_name, tool_input_json, risk_label, "
        "       project_id, ticket_id, agent_type, status, created_at "
        "FROM permission_requests WHERE status='pending' "
        "ORDER BY created_at DESC"
    )


async def history(store, limit):
    return await store.fetch_all(
        "SELECT id, tool_name, risk_label, project_id, ticket_id, "
        "       status, created_at, resolved_at "
        "FROM permission_requests "
        "ORDER BY created_at DESC LIMIT ?",
        (limit,),
    )
