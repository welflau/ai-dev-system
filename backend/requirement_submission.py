"""表单和聊天共用的需求提交协议；只有实际认领分析的请求会派单。"""
import asyncio
import json

from events import event_manager
from repositories import requirement_intake as intake
from runtime_facade import get_orchestrator
from utils import generate_id, now_iso

VALID_PRIORITIES = ("critical", "high", "medium", "low")


def _schedule(project_id, rid):
    asyncio.create_task(get_orchestrator().handle_requirement(project_id, rid))


async def analyze(store, pid, rid, schedule, *, publish_log, automatic=False):
    current, log = await intake.transition(store, pid, rid, automatic=automatic)
    if log:
        if publish_log:
            await event_manager.publish_to_project(pid, "log_added", log)
        await event_manager.publish_to_project(pid, "requirement_analyzing", {"id": rid, "title": current["title"]})
        schedule(pid, rid)
    return current, bool(log)


async def create(store, pid, title, description, priority, *, chat=False, paused=False, module=None, tags=None,
                 use_aigc=False, message_id=None, session_id=None, material_ids=(), schedule=_schedule):
    stamp, rid = now_iso(), generate_id("REQ")
    data = dict(id=rid, project_id=pid, title=title, description=description, priority=priority,
                status="paused" if paused else "submitted", submitter="chat_assistant" if chat else "user",
                prd_content=None, module=module, tags=json.dumps(tags) if tags else None, estimated_hours=None,
                actual_hours=None, use_aigc=int(use_aigc), created_at=stamp, updated_at=stamp, completed_at=None)
    card = (dict(type="requirement_created", requirement_id=rid, title=title, description=description, priority=priority,
                 message=f"需求「{title}」已创建，" + ("已暂停。" if paused else "正在自动分析拆单...")) if chat else None)
    log, description = await intake.submit(
        store, data, agent="ChatAssistant" if chat else None, message=f"通过聊天助手创建需求「{title}」" if chat else f"需求「{title}」已提交",
        card=card, message_id=message_id, session_id=session_id, material_ids=material_ids)
    if not chat:
        await event_manager.publish_to_project(pid, "log_added", log)
    await event_manager.publish_to_project(pid, "requirement_created", {"id": rid, "title": title})
    if not paused:
        current, _ = await analyze(store, pid, rid, schedule, publish_log=not chat, automatic=not chat)
        if current:
            data["status"] = current["status"]
    if card:
        card["description"] = description
        if data["status"] not in ("submitted", "analyzing", "paused"):
            card["message"] = f"需求「{title}」已创建，当前状态：{data['status']}。"
        elif data["status"] == "paused":
            card["message"] = f"需求「{title}」已创建，已暂停。"
        return card
    return data


async def from_chat(store, pid, title, description, priority=None, **kwargs):
    title, description = (title or "").strip(), (description or "").strip()
    if not title or not description:
        raise ValueError("需求标题和描述不能为空")
    return await create(store, pid, title, description, priority if priority in VALID_PRIORITIES else "medium",
                        chat=True, **kwargs)
