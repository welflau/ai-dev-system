"""按会话归属读取轨迹，将消息、LLM 调用、工具调用组成有序的对话轮次。"""
from collections import defaultdict
import json

from database import db

_INFER_OWNER = object()

# 调用表没有 session_id。带 project_id 的调用只需在本项目内唯一归属；
# 不带 project_id 的历史调用（含全局聊天）则需要轮次在所有消息中唯一归属。
# ?1 是消息项目标记，?2 是会话 ID；不把整个长会话展开成 IN 参数列表。
_TURN_SCOPE = """
    WITH turn_scope AS (
        SELECT turn_id,
               MAX(project_id IS NOT ?1 OR session_id IS NOT ?2) AS used_elsewhere,
               MAX(project_id IS ?1 AND session_id IS NOT ?2) AS reused_in_project
        FROM chat_messages
        WHERE turn_id IN (
            SELECT turn_id FROM chat_messages WHERE project_id = ?1 AND session_id = ?2 AND turn_id != ''
        )
        GROUP BY turn_id
    )
"""
_CALL_FILTER = """
    JOIN turn_scope AS s ON s.turn_id = c.turn_id
    WHERE (c.project_id = ?1 AND s.reused_in_project = 0)
       OR (c.project_id IS NULL AND s.used_elsewhere = 0)
    ORDER BY COALESCE(c.started_at, c.created_at), c.id
"""
_LLMS = _TURN_SCOPE + """
    SELECT c.id, agent_type, action, model, input_tokens, output_tokens, duration_ms,
           cost_usd, status, tools_json, c.turn_id, started_at, created_at
    FROM llm_conversations AS c
""" + _CALL_FILTER
_TOOLS = _TURN_SCOPE + """
    SELECT c.id, tool_name, agent_type, duration_ms, success, input_summary, output_summary,
           error_msg, c.turn_id, started_at, created_at
    FROM tool_audit_log AS c
""" + _CALL_FILTER


def _json_or(raw, default):
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return default


def _message(row):
    msg = dict(row)
    msg["thinking"] = _json_or(msg.pop("thinking_json", None), []) or []
    action = msg.pop("action_data", None)
    if action:
        msg["action"] = _json_or(action, None)
    return msg


def _llm(row):
    call = dict(row)
    tools = call.pop("tools_json", None)
    if tools:
        call["tools"] = _json_or(tools, []) or []
    return call


def _by_turn(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["turn_id"]].append(row)
    return groups


def _first_time(calls):
    return min((c.get("started_at") or c.get("created_at") or "" for c in calls), default="")


def _turn(tid, messages, llms, tools):
    times = (messages[0]["created_at"], _first_time(llms), _first_time(tools))
    return {
        "turn_id": tid, "started_at": min(filter(None, times), default=""),
        "messages": messages, "llm_calls": llms,
        "tool_calls": [t for t in tools if t["tool_name"] != "query_engine:done"],
        "session_end": next((t for t in tools if t["tool_name"] == "query_engine:done"), None),
        "total_input_tokens": sum(c["input_tokens"] or 0 for c in llms),
        "total_output_tokens": sum(c["output_tokens"] or 0 for c in llms),
        "total_cost_usd": round(sum(c["cost_usd"] or 0 for c in llms), 6),
    }


async def read_trace(session_id: str, *, owner=_INFER_OWNER):
    sql = "SELECT title, project_id FROM chat_sessions WHERE id = ?"
    if owner is _INFER_OWNER:
        session = await db.fetch_one(sql, (session_id,))
    else:
        session = await db.fetch_one(sql + " AND project_id IS ?", (session_id, owner))
    if session is None:
        return None
    project = session["project_id"]
    params = ("__global__" if project is None else project, session_id)
    rows = await db.fetch_all(
        """SELECT id, project_id, role, content, action_type, action_data, thinking_json,
                  turn_id, api_format, cli_type, llm_model, created_at
           FROM chat_messages WHERE project_id = ? AND session_id = ? ORDER BY created_at, id""", params)
    turns, orphans = defaultdict(list), []
    for row in rows:
        msg = _message(row)
        (turns[msg["turn_id"]] if msg["turn_id"] else orphans).append(msg)

    timeline = []
    if turns:
        llms = _by_turn(_llm(r) for r in await db.fetch_all(_LLMS, params))
        tools = _by_turn(await db.fetch_all(_TOOLS, params))
        timeline = [_turn(tid, msgs, llms[tid], tools[tid]) for tid, msgs in turns.items()]
        timeline.sort(key=lambda t: (t["started_at"], t["turn_id"]))
    return {
        "session_id": session_id, "title": session["title"] or "",
        "project_id": params[0] if rows else project,  # 空的全局会话历来返回 null。
        "turns": timeline, "orphan_messages": orphans,
    }
