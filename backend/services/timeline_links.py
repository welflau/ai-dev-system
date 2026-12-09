"""时间轴上的对话与命令跳转只指向同一工单的实际记录。"""
from bisect import bisect_left
import logging

from repositories import ticket_timeline as rows
from services.chat.ticket_feed import FEED_LOG_ACTIONS
from time_utils import parse_time

logger = logging.getLogger(__name__)


def instant(stamp):
    try:
        return parse_time(stamp).timestamp()
    except (TypeError, ValueError, AttributeError, OverflowError, OSError):
        return None


def sort_time(item):
    stamp = item.get("created_at") or ""
    value = instant(stamp)
    # 旧记录没有时间的排在最前；无法解析的文本保留为末尾可见记录。
    return (0, "") if not stamp else (1, value) if value is not None else (2, str(stamp))


async def chat_anchors(store, ticket_id, items):
    pairs = []
    if any(item.get("action") == "llm_call" for item in items):
        try:
            pairs = [(t, c["id"]) for c in await rows.conversations(store, ticket_id)
                     if (t := instant(c.get("created_at"))) is not None]
        except Exception:
            logger.debug("工单 %s 的对话暂不可用", ticket_id, exc_info=True)
    pairs.sort(key=lambda p: p[0])
    times = [t for t, _ in pairs]
    for item in items:
        if item.get("_type") != "log":
            continue
        action = item.get("action")
        if action in FEED_LOG_ACTIONS:
            item["_chat_anchor"] = item["id"]
        elif action == "llm_call" and pairs and (t := instant(item.get("created_at"))) is not None:
            i = bisect_left(times, t)
            gap, key = min(((abs(times[j] - t), pairs[j][1]) for j in (i-1, i) if 0 <= j < len(pairs)),
                           key=lambda pair: pair[0])
            if gap <= 3:
                item["_chat_anchor"] = f"{key}_resp"
    return items


async def command_refs(store, ticket_id, items):
    try:
        records = await rows.commands(store, ticket_id)
    except Exception:
        logger.debug("工单 %s 的命令记录暂不可用", ticket_id, exc_info=True)
        return items
    by_log = {r["log_id"]: r["id"] for r in records if r.get("log_id")}
    ids = {r["id"] for r in records}
    for item in items:
        key = by_log.get(item.get("id"))
        if not key:
            task = str((item.get("_detail") or {}).get("task_id") or "")
            if task.startswith("TCMD-") and task in ids:
                key = task
        if key:
            item["_task_ref"] = key
    return items
