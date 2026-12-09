"""
自动化任务调度器
asyncio 循环，每分钟 tick 一次，到期任务直接调 LLM，结果通过 SSE 推送
"""
from time_utils import utc_now
import asyncio
import logging
import time
from datetime import datetime
from typing import Optional

from database import db
from repositories import automation as tasks_repo
from events import event_manager
from utils import generate_id, now_iso

logger = logging.getLogger("automation")


def _now_utc() -> datetime:
    return utc_now().replace(tzinfo=None)


def _compute_next_run(cron_expr: str, after: Optional[datetime] = None) -> Optional[str]:
    """用 croniter 计算下次触发时间（ISO 8601 UTC）"""
    try:
        from croniter import croniter
        base = after or _now_utc()
        it = croniter(cron_expr, base)
        nxt: datetime = it.get_next(datetime)
        return nxt.strftime("%Y-%m-%dT%H:%M:%S")
    except Exception as e:
        logger.warning("cron 解析失败 '%s': %s", cron_expr, e)
        return None


async def _run_task(task):
    await run_task(db, task, triggered_by="auto")


async def run_task(store, task, *, triggered_by):
    """执行单个自动化任务：调 LLM → 存结果 → 推 SSE"""
    task_id = task["id"]
    project_id = task["project_id"]
    run_id = generate_id("run")
    started_at = now_iso()
    start_ts = time.monotonic()

    await tasks_repo.start_run(store, task_id, run_id, triggered_by, started_at)

    # SSE: 开始
    try:
        await event_manager.publish_to_project(project_id, "automation_task_started", {
            "task_id": task_id,
            "task_name": task["name"],
            "run_id": run_id,
        })
    except Exception:
        logger.warning("自动化任务事件推送失败: %s", task_id, exc_info=True)

    status = "failed"
    result_msg: Optional[str] = None
    error_msg: Optional[str] = None

    try:
        from llm_client import llm_client
        model = task.get("model") or "auto"
        kwargs = {}
        if model and model != "auto":
            kwargs["model"] = model

        reply = await llm_client.chat(
            messages=[{"role": "user", "content": task["prompt"]}],
            max_tokens=2048,
            **kwargs,
        )
        result_msg = reply[:500] if reply else ""
        status = "success"
    except Exception as e:
        error_msg = str(e)[:300]
        logger.error("自动化任务执行失败 task=%s: %s", task_id[:12], e)

    finished_at = now_iso()
    duration_ms = int((time.monotonic() - start_ts) * 1000)

    await tasks_repo.finish_run(store, task_id, run_id, status, finished_at, duration_ms, result_msg, error_msg)

    # SSE: 完成
    try:
        await event_manager.publish_to_project(project_id, "automation_task_finished", {
            "task_id": task_id,
            "task_name": task["name"],
            "run_id": run_id,
            "status": status,
            "result_msg": result_msg,
            "duration_ms": duration_ms,
        })
    except Exception:
        logger.warning("自动化任务事件推送失败: %s", task_id, exc_info=True)

    logger.info("自动化任务完成 task=%s status=%s duration=%dms", task_id[:12], status, duration_ms)


async def _tick() -> None:
    """单次轮询：找到期任务并派发"""
    now = _now_utc()
    now_str, today_str = now.strftime("%Y-%m-%dT%H:%M:%S"), now.date().isoformat()
    try:
        tasks = await tasks_repo.due(db, now_str)
    except Exception as e:
        logger.error("自动化轮询 DB 查询失败: %s", e)
        return

    for task in tasks:
        # 检查有效日期范围
        valid_from = task.get("valid_from")
        valid_until = task.get("valid_until")
        if valid_from and today_str < valid_from[:10]:
            continue
        if valid_until and today_str > valid_until[:10]:
            await tasks_repo.advance(db, task, enabled=0, next_run=task["next_run_at"])
            continue
        if task.get("schedule_type") == "once":
            enabled, next_run = 0, None
        else:
            cron_expr = task.get("cron_expr")
            next_run = _compute_next_run(cron_expr, now) if cron_expr else None
            if not next_run:
                await tasks_repo.advance(db, task, enabled=0, next_run=None)
                continue
            enabled = 1
        if not await tasks_repo.advance(db, task, enabled=enabled, next_run=next_run):
            continue
        asyncio.create_task(_run_task(dict(task)))
        logger.info("自动化任务触发 task=%s '%s'", task["id"][:12], task.get("name", ""))


async def automation_loop() -> None:
    """主调度循环，每 60s 执行一次 tick"""
    logger.info("自动化调度器已启动（每 60s 轮询）")
    while True:
        try:
            await _tick()
        except Exception as e:
            logger.error("自动化调度 tick 异常: %s", e, exc_info=True)
        await asyncio.sleep(60)
