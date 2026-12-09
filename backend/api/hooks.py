"""
Hooks 可观测性 API

GET /api/hooks/status   — 注册列表 + Shell 限流计数 + 今日调用总量
GET /api/hooks/stats    — 近 N 小时工具调用统计（from tool_audit_log）
"""
import utils
import json
import logging
from datetime import timedelta
from time_utils import wall_now
from database import db
from repositories import hook_audit
from fastapi import APIRouter

router = APIRouter(prefix="/api/hooks", tags=["hooks"])


@router.get("/status")
async def hooks_status():
    """返回 Hook 注册列表、调用统计、Shell 限流计数器"""
    from hooks.registry import hook_registry
    from hooks.builtin import _shell_call_counts, _SHELL_LIMIT_PER_TICKET

    # Hook 调用统计
    hook_list = hook_registry.get_stats()

    # Shell 限流计数（内存）
    shell_limits = {
        tid: {"count": cnt, "limit": _SHELL_LIMIT_PER_TICKET,
              "pct": round(cnt / _SHELL_LIMIT_PER_TICKET * 100)}
        for tid, cnt in _shell_call_counts.items()
        if cnt > 0
    }

    # 今日工具调用总量
    try:
        today = utils.now_iso()[:10]  # YYYY-MM-DD
        row = await hook_audit.totals(db, today + "T00:00:00")
        today_calls  = row["total"]  if row else 0
        today_errors = row["errors"] if row else 0
    except Exception:
        logging.getLogger(__name__).debug("读取当日工具统计失败", exc_info=True)
        today_calls = today_errors = 0

    return {
        "hooks":        hook_list,
        "hook_count":   len(hook_list),
        "shell_limits": shell_limits,
        "today_calls":  today_calls,
        "today_errors": today_errors,
    }


@router.get("/stats")
async def hooks_stats(hours: int = 1):
    """近 N 小时各工具调用次数、错误数、平均耗时"""

    since = (wall_now() - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%S")

    try:
        rows = await hook_audit.by_tool(db, since)
        by_tool = [dict(r) for r in rows]
    except Exception:
        logging.getLogger(__name__).debug("读取工具统计失败", exc_info=True)
        by_tool = []

    return {
        "period_hours": hours,
        "since":        since,
        "by_tool":      by_tool,
        "total_calls":  sum(r["calls"] for r in by_tool),
    }


@router.get("/global-logs")
async def get_global_chat_logs(since: str = None, limit: int = 50):
    """全局聊天工具调用日志（project_id IS NULL），供前端轮询显示"""

    if not since:
        since = (wall_now() - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%S")

    rows = await hook_audit.global_logs(db, since, limit)
    logs = []
    for r in rows:
        tool = r["tool_name"] or "?"
        dur = int(r["duration_ms"] or 0)
        parts = [f"{tool} ({dur}ms)"]
        if r["input_summary"]:
            parts.append(f"→ {r['input_summary'][:60]}")
        if r["error_msg"]:
            parts.append(f"❌ {r['error_msg'][:80]}")
        elif r["output_summary"]:
            parts.append(f"✓ {r['output_summary'][:80]}")
        logs.append({
            "id":            f"gl-{r['created_at']}",
            "agent_type":    r["agent_type"] or "ChatAssistant",
            "action":        f"chat:{tool}",
            "detail":        json.dumps({
                "message":        " | ".join(parts),
                "input_summary":  r["input_summary"] or "",
                "output_summary": r["output_summary"] or "",
                "error_msg":      r["error_msg"] or "",
                "duration_ms":    dur,
            }, ensure_ascii=False),
            "level":         "error" if r["error_msg"] else "info",
            "created_at":    r["created_at"],
        })
    return {"logs": logs, "since": since}
