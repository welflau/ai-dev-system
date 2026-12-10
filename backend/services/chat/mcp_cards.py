"""项目 MCP 确认卡的草稿、历史消息和 SSE 交付协议。"""
import logging

from project_traits import web_requirement_rejection
from repositories import chat_cards, projects, requirement_lifecycle

logger = logging.getLogger(__name__)


class MissingTitle(ValueError):
    pass


_TITLE_ERRORS = {"confirm_bug": "Bug 标题不能为空", "confirm_direct_ticket": "工单标题不能为空",
                 "confirm_requirement": "需求标题不能为空"}


def _one_of(value, choices, default):
    return value if value in choices else default


async def draft(store, project_id, name, data):
    if name == "generate_video":
        # 即时生视频：不建项目、不拆需求，出参数卡，用户点「生成」才入队
        from chat_video import normalize_options
        opts = normalize_options(data)
        if not opts["prompt"]:
            return {"status": "error", "message": "视频画面描述不能为空"}
        return {"action": {"type": "generate_video", **opts}}
    if name == "close_requirement":
        card = await requirement_lifecycle.close_card(
            store, project_id, data.get("requirement_id"), (data.get("reason") or "").strip())
        if card["type"] == "error":
            return {"status": "error", "message": card["message"]}
        return {"action": card}
    if name not in _TITLE_ERRORS:
        return {"status": "no_action", "reason": f"unknown action: {name}"}
    title = (data.get("title") or "").strip()
    if not title:
        raise MissingTitle(_TITLE_ERRORS[name])
    desc = (data.get("description") or "").strip()
    card = {"type": name, "title": title, "description": desc}
    priorities = ("critical", "high", "medium", "low")
    if name == "confirm_requirement":
        blocked = web_requirement_rejection(await projects.chat_traits(store, project_id), title, desc)
        if blocked:
            return {"status": "error", "message": blocked}
        card.update(priority=_one_of(data.get("priority"), priorities, "medium"), use_aigc=bool(data.get("use_aigc")))
    elif name == "confirm_bug":
        card.update(priority=_one_of(data.get("priority"), priorities, "high"), requirement_id=data.get("requirement_id") or "")
    else:
        card.update(ticket_type=_one_of(data.get("type") or data.get("ticket_type"),
                                        ("feature", "bugfix", "refactor", "test", "doc"), "feature"),
                    start_from=_one_of(data.get("start_from"), ("pending", "architecture_done", "development_in_progress"), "pending"),
                    use_aigc=bool(data.get("use_aigc")))
    return {"action": card}


def history_text(card):
    kind, title = card["type"], card.get("title", "")
    if kind == "confirm_close_requirement":
        return card.get("message") or f"确认关闭需求「{title}」？"
    if kind == "switch_project":
        return card.get("message") or f"项目「{card.get('project_name', '')}」已存在"
    if kind == "confirm_project":
        return f"项目草稿「{card.get('name', '')}」已生成，请在下方确认："
    if kind == "generate_video":
        return f"生视频参数卡：{(card.get('prompt') or '')[:40]}，请在下方确认："
    label = {"confirm_bug": "缺陷", "confirm_direct_ticket": "工单", "confirm_requirement": "需求"}[kind]
    return f"{label}草稿「{title}」已生成，请在下方确认："


async def deliver(store, project_id, card, save_message, events):
    message_id = None
    try:
        session = await chat_cards.latest_session(store, project_id)
        message_id = await save_message(project_id, "assistant", history_text(card), action=card, session_id=session)
        if message_id:
            await chat_cards.mark_pending(store, project_id, message_id)
    except Exception:
        logger.warning("确认卡未能完整保存，继续发送 SSE", exc_info=True)
    if message_id:
        card["_message_id"] = message_id
    await events.publish_to_project(project_id, "chat_mcp_action", {"action": card, "msg_id": message_id})
    if message_id:
        await events.publish_to_project(project_id, "chat_mcp_action_id", {
            "msg_id": message_id, "action_type": card["type"], "title": card.get("title") or card.get("name") or ""})
    return {"status": "ok", "action_type": card["type"], "msg_id": message_id, "action": card}
