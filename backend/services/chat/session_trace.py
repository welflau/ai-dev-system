"""按会话归属读取轨迹，将消息、LLM 调用、工具调用组成有序的对话轮次。"""
from collections import defaultdict
import json

from repositories import session_trace as trace_repo
from database import db

_INFER_OWNER = object()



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
    session = await trace_repo.session_row(db, session_id, owner=owner, infer_owner=owner is _INFER_OWNER)
    if session is None:
        return None
    project = session["project_id"]
    params = ("__global__" if project is None else project, session_id)
    rows = await trace_repo.messages(db, params)
    turns, orphans = defaultdict(list), []
    for row in rows:
        msg = _message(row)
        (turns[msg["turn_id"]] if msg["turn_id"] else orphans).append(msg)

    timeline = []
    if turns:
        llms = _by_turn(_llm(r) for r in await trace_repo.model_calls(db, params))
        tools = _by_turn(await trace_repo.tool_calls(db, params))
        timeline = [_turn(tid, msgs, llms[tid], tools[tid]) for tid, msgs in turns.items()]
        timeline.sort(key=lambda t: (t["started_at"], t["turn_id"]))
    return {
        "session_id": session_id, "title": session["title"] or "",
        "project_id": params[0] if rows else project,  # 空的全局会话历来返回 null。
        "turns": timeline, "orphan_messages": orphans,
    }
