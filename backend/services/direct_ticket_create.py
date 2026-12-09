"""直接工单的分类及素材；建单成功后才标记素材已使用。"""
import logging

from materials.registry import material_registry
from repositories import direct_tickets
from ticket_classifier import classify_start_from
from utils import generate_id, now_iso

logger = logging.getLogger(__name__)
VALID_STARTS = {"pending", "architecture_done", "development_in_progress"}


def _start(req, kind):
    if req.start_from != "pending":
        return req.start_from if req.start_from in VALID_STARTS else "pending"
    try:
        return classify_start_from(req.title, req.description, kind)
    except Exception:
        logger.warning("请求自动分类失败，回退 pending", exc_info=True)
        return "pending"


async def create(store, pid, req):
    kind = req.type if req.type in {"feature", "bugfix", "refactor", "test", "doc"} else "feature"
    status = _start(req, kind)
    tid = generate_id("TK")
    description = req.description.strip()
    linked = False
    if req.material_ids:
        try:
            description += await material_registry.markdown_links(req.material_ids)
            linked = True
        except Exception:
            logger.warning("读取工单素材失败", exc_info=True)
    rid = await direct_tickets.create(store, pid, {
        "id": tid, "title": req.title.strip(), "description": description, "type": kind, "module": req.module or "other",
        "priority": req.priority, "status": status, "estimated_hours": req.estimated_hours,
        "use_aigc": int(req.use_aigc), "created_at": now_iso(),
    }, req.title, req.source_message_id, req.source_session_id)
    if linked:
        try:
            await material_registry.mark_promoted(req.material_ids, "ticket", tid)
        except Exception:
            logger.warning("工单 %s 已创建，关联素材状态更新失败", tid, exc_info=True)
    return tid, rid, status
