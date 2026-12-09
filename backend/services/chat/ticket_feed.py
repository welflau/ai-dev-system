"""把会话、编排事件和评论按工单汇总，保持同一时间戳下的原有顺序。"""
from collections import defaultdict
import logging

from repositories import ticket_feed as source
from services.chat.feed_messages import conversation_pair, json_field, react_step
from services.chat.assignments import AssignmentIndex

logger = logging.getLogger(__name__)
_PROJECT_ACTIONS = ("assign", "complete", "accept", "reject", "error", "start", "llm_call")

# 时间轴只为这些可在单工单对话里定位的事件生成跳转。
FEED_LOG_ACTIONS = {
    "assign", "complete", "thought_start", "thought_done", "tool_start", "tool_done", "react_tool",
    "skill_step_done", "planning_done", "architecture_done", "openspec_propose", "openspec_apply",
    "openspec_apply_started", "openspec_apply_partial", "openspec_apply_failed", "openspec_verify",
    "phase_reset", "change_detected", "milestone_architecture",
}


def _comment(row):
    return {"type": "comment", **{k: row[k] for k in ("id", "author", "author_type", "content", "phase", "created_at")}}


def _project_log(row):
    raw = row["detail"] or ""
    detail = json_field(raw, {"message": raw})
    return {**{k: row[k] for k in ("id", "action", "from_status", "to_status", "level", "created_at")},
            "type": "log", "agent_type": row["agent_type"] or "System", "message": detail.get("message", "")}


def _detail_event(row):
    d = json_field(row["detail"], {})
    return {"id": row["id"], "role": "event", "event_type": row["action"], "agent_type": row["agent_type"] or "System",
            "from_status": row["from_status"] or "", "to_status": row["to_status"] or "",
            "summary": d.get("message") or "", "files": d.get("file_paths") or d.get("git_files") or d.get("files") or [],
            "output_summary": d.get("output_summary") or "", "errors_summary": d.get("errors_summary") or "",
            "level": row["level"] or "info", "created_at": row["created_at"], "is_event": True}


def _add_comment_threads(by_ticket, comments):
    replies = defaultdict(list)
    for row in comments:
        if row["reply_to_comment_id"]:
            replies[row["reply_to_comment_id"]].append(_comment(row))
    for row in comments:
        if not row["reply_to_comment_id"]:
            by_ticket[row["ticket_id"]].append({**_comment(row), "replies": replies[row["id"]]})


async def project_feed(store, project_id):
    tickets = await source.project_tickets(store, project_id)
    if not tickets:
        return {"tickets": [], "total_tickets": 0, "total_messages": 0}
    by_ticket = defaultdict(list)
    transitions = defaultdict(list)
    for r in await source.transitions(store, project_id):
        transitions[r["ticket_id"]].append(r)
    indexes = {t["id"]: AssignmentIndex(t, transitions[t["id"]]) for t in tickets}
    for row in await source.conversations(store, project_id):
        pair = conversation_pair(row, preview=True)
        if (index := indexes.get(row["ticket_id"])) and (items := index.for_reply(row)):
            pair[1]["assignments"] = items
        by_ticket[row["ticket_id"]].extend(pair)
    for row in await source.logs(store, project_id, _PROJECT_ACTIONS):
        by_ticket[row["ticket_id"]].append(_project_log(row))
    _add_comment_threads(by_ticket, await source.comments(store, project_id))
    result = []
    for ticket in tickets:
        messages = sorted(by_ticket[ticket["id"]], key=lambda m: m["created_at"])[-50:]
        result.append({**{k: ticket[k] for k in ("id", "title", "status")}, "messages": messages})
    return {"tickets": result, "total_tickets": len(result), "total_messages": sum(len(t["messages"]) for t in result)}


async def ticket_feed(store, project_id, ticket):
    tid = ticket["id"]
    conversations = await source.conversations(store, project_id, tid)
    by_minute = defaultdict(list)
    for row in await source.logs(store, project_id, ("react_tool",), tid):
        by_minute[(row["created_at"] or "")[:16]].append(react_step(row))
    messages = []
    index = AssignmentIndex(ticket, await source.transitions(store, project_id, tid))
    for row in conversations:
        items = index.for_reply(row)
        pair = conversation_pair(row, preview=False, react_steps=by_minute[(row["created_at"] or "")[:16]],
                                 verified_steps=bool(items))
        if items:
            pair[1]["assignments"] = items
        messages.extend(pair)
    try:
        messages.extend(_detail_event(row) for row in await source.logs(store, project_id, FEED_LOG_ACTIONS, tid))
    except Exception as exc:
        logger.debug("合并 ticket_logs 失败（不影响主流）: %s", exc)
    try:
        for row in await source.comments(store, project_id, tid):
            messages.append({**_comment(row), "role": "user" if row["author_type"] == "human" else "assistant",
                             "content": row["content"] or "", "ticket_id": tid, "is_comment": True})
    except Exception as exc:
        logger.debug("合并 ticket_comments 失败（不影响主流）: %s", exc)
    messages.sort(key=lambda m: m.get("created_at") or "")
    return {"ticket": {k: ticket[k] for k in ("id", "title", "status")}, "messages": messages,
            "total": len(conversations)}
