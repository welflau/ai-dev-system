"""工单当前动作的耗时、静默时长与看板徽标。"""
from datetime import datetime
from time_utils import wall_now


def compute_ticket_action_progress(
    started_at: str | None,
    updated_at: str | None,
    *,
    now: datetime | None = None,
) -> dict:
    """elapsed / silence / health。

    `now_iso()` 写的是本地 naive ISO。若按 UTC 解析，东八区会出现负 elapsed，
    health 会一直是 active，前端就永远不提示「卡住了」。
    """
    now_aw = now or wall_now().astimezone()
    if now_aw.tzinfo is None:
        now_aw = now_aw.replace(tzinfo=wall_now().astimezone().tzinfo)

    def _parse(s: str | None):
        if not s:
            return None
        raw = str(s).strip()
        try:
            if raw.endswith("Z"):
                raw = raw[:-1] + "+00:00"
            dt = datetime.fromisoformat(raw)
        except Exception:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=now_aw.tzinfo)
        return dt.astimezone(now_aw.tzinfo)

    started = _parse(started_at)
    updated = _parse(updated_at)

    elapsed_ms = None
    if started is not None:
        elapsed_ms = max(0, int((now_aw - started).total_seconds() * 1000))

    silence_ms = None
    if updated is not None:
        silence_ms = max(0, int((now_aw - updated).total_seconds() * 1000))

    if updated is None:
        if elapsed_ms is None or elapsed_ms < 60_000:
            health = "starting"
        elif elapsed_ms < 300_000:
            health = "silent"
        else:
            health = "zombie"
    elif silence_ms is None or silence_ms < 60_000:
        health = "active"
    elif silence_ms < 300_000:
        health = "silent"
    else:
        health = "zombie"

    return {
        "elapsed_ms": elapsed_ms,
        "silence_ms": silence_ms,
        "health": health,
    }


def detail(ticket):
    ticket_id = ticket["id"]
    current_action = ticket.get("current_action")
    if not current_action:
        return {
            "ticket_id": ticket_id,
            "current_action": None,
            "health": None,
        }

    prog = compute_ticket_action_progress(
        ticket.get("current_action_started_at"),
        ticket.get("current_action_updated_at"),
    )
    return {
        "ticket_id": ticket_id,
        "current_action": current_action,
        "started_at": ticket.get("current_action_started_at"),
        "elapsed_ms": prog["elapsed_ms"],
        "latest_log": ticket.get("current_action_latest_log"),
        "latest_log_at": ticket.get("current_action_updated_at"),
        "silence_ms": prog["silence_ms"],
        "health": prog["health"],
    }
