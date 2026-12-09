"""会话侧栏的只读数据；不加载对话正文、提示词或工具输出。"""
from database import db
from repositories import projects, session_trace


def _usage(calls):
    def total(field):
        values = [c[field] for c in calls if c[field] is not None]
        return sum(values) if values else None

    cost = total("cost_usd")
    return {
        "calls": len(calls),
        "input_tokens": total("input_tokens"),
        "output_tokens": total("output_tokens"),
        # 旧记录把无法估算的价格存为 0，不能将它显示为免费。
        "estimated_cost_usd": round(cost, 6) if cost else None,
    }


async def read_session_info(session_id: str, owner: str | None):
    session = await session_trace.session_row(db, session_id, owner=owner)
    if session is None:
        return None
    params = (owner if owner is not None else "__global__", session_id)
    stats, turn, model = await session_trace.message_summary(db, params)
    calls = await session_trace.summary_calls(db, params)
    recent = next((c for c in reversed(calls) if c["action"] != "compact_history"), {})
    actual_model = recent.get("model") or model.get("llm_model")
    api_format = model.get("api_format") if actual_model == model.get("llm_model") else None
    repo = await projects.find_repo_location(db, owner) if owner is not None else None
    return {
        "session_id": session_id,
        "title": session["title"] or "",
        "directory": (repo or {}).get("git_repo_path"),
        "model": actual_model,
        "transport": (model.get("cli_type") or "CLI") if api_format == "cli" else api_format,
        "context": {**stats, "last_input_tokens": recent.get("input_tokens")},
        "usage": {
            "turn": _usage([c for c in calls if c["turn_id"] == turn]),
            "session": _usage(calls),
            "recent_outputs": [c["output_tokens"] for c in calls if c["output_tokens"] is not None][-16:],
        },
        "media": await session_trace.media_summary(db, params),
    }
