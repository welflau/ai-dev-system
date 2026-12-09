"""CLI 任务登记、按项目接收回调、持久化和取消。"""
from repositories import cli_tasks as cli_tasks_repo
import asyncio
import logging
import sys

from fastapi import HTTPException
from database import db
from events import event_manager
from services.chat.cli_state import state
from utils import now_iso

logger = logging.getLogger(__name__)
_CLI_TASKS = state.tasks
_CLI_TASKS_MAX = 200


async def _cli_task_db_upsert(task_id: str, title: str, tool: str, status: str,
                               output: str, duration_ms: int, created_at: str,
                               project_id: str = "", session_key: str = "",
                               session_label: str = "") -> None:
    try:
        await cli_tasks_repo.upsert(db, task_id, project_id or "", title, tool, status, output, duration_ms, created_at, now_iso(), session_key or "", session_label or "")
    except Exception as e:
        logger.debug("cli_task_db_upsert failed: %s", e)


def _cli_task_add(task_id: str, title: str, tool: str, project_id: str = "",
                  session_key: str = "", session_label: str = "") -> None:
    """注册一个 CLI 工具任务（内存 + DB）"""
    if not task_id or task_id in _CLI_TASKS:
        return
    ts = now_iso()
    _CLI_TASKS[task_id] = {
        "id": task_id, "type": "cli_task",
        "title": title, "tool": tool,
        "status": "running",
        "output_lines": [],
        "created_at": ts,
        "duration_ms": 0,
        "project_id": project_id,
        "session_key": session_key,
        "session_label": session_label,
    }
    # 超过上限时删掉最旧的已完成任务
    if len(_CLI_TASKS) > _CLI_TASKS_MAX:
        done = [k for k, v in _CLI_TASKS.items() if v["status"] != "running"]
        for k in done[:len(_CLI_TASKS) - _CLI_TASKS_MAX]:
            _CLI_TASKS.pop(k, None)
    # 异步写 DB（fire-and-forget）
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_cli_task_db_upsert(task_id, title, tool, "running", "", 0, ts,
                                             project_id, session_key, session_label))
    except RuntimeError:
        logger.debug("无运行中事件循环，CLI 任务仅记入内存")


def _cli_task_finish(task_id: str, result: str, duration_ms: float, success: bool) -> None:
    """标记任务完成，存入输出（内存 + DB）"""
    t = _CLI_TASKS.get(task_id)
    if not t or t["status"] != "running":
        return
    status = "success" if success else "error"
    t["status"] = status
    t["duration_ms"] = int(duration_ms)
    lines = result.splitlines()[-500:] if result else []
    t["output_lines"] = lines
    output_text = "\n".join(lines)
    # 异步写 DB（fire-and-forget）
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_cli_task_db_upsert(
            task_id, t["title"], t["tool"], status,
            output_text, int(duration_ms), t["created_at"], t.get("project_id", ""),
            t.get("session_key", ""), t.get("session_label", ""),
        ))
    except RuntimeError:
        logger.debug("无运行中事件循环，CLI 任务仅记入内存")


async def stop_managed(owner, tid):
    proc = state.managed(owner, tid)
    if proc is None or proc.returncode is not None:
        return False
    try:
        if sys.platform == "win32" and proc.pid:
            child = await asyncio.create_subprocess_exec(
                "taskkill", "/F", "/T", "/PID", str(proc.pid),
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            return await child.wait() == 0
        proc.terminate()
        return True
    except OSError:
        logger.debug("托管任务无法停止：%s", tid, exc_info=True)
        return False


async def _cancel_cli_task_impl(task_id, project_id=""):
    t = _CLI_TASKS.get(task_id)
    if not t or t["status"] != "running" or (t.get("project_id") or "") != project_id:
        raise HTTPException(400, "任务不在运行或无法停止")
    # 在第一次 await 之前认领，迟到的输出/退出回调不会覆盖取消。
    t["status"] = "cancelled"
    lines = [*(t.get("output_lines") or [])[-40:], "[已停止]"]
    proc = state.managed(project_id, task_id)
    killed = await stop_managed(project_id, task_id)
    if proc is not None and not killed and proc.returncode is None:
        t["status"] = "running"
        raise HTTPException(409, "托管进程仍在运行，未能停止")
    t["output_lines"] = lines
    dur = int(t.get("duration_ms") or 0)
    await _cli_task_db_upsert(task_id, t["title"], t["tool"], "cancelled", "\n".join(lines), dur,
                              t["created_at"], project_id, t.get("session_key",""), t.get("session_label",""))
    await event_manager.publish("project:"+project_id if project_id else "global", "cli_task_done", {
        "task_id": task_id, "status": "cancelled", "exit_code": -1, "duration_s": round(dur/1000,1)})
    return {"ok": True, "killed": killed, "status": "cancelled"}



async def cli_task_event(req):
    """
    MCP run_command 工具通过此接口推 CLI 任务事件。
    后端更新内存任务表并通过 SSE 实时推送到前端。
    """
    etype = req.event_type
    data  = req.data
    pid   = req.project_id
    task_id = data.get("task_id", "")

    current = _CLI_TASKS.get(task_id)
    if not task_id or etype not in ("cli_task_start","cli_task_line","cli_task_done"):
        raise HTTPException(400, "无效的 CLI 任务事件")
    if current and (current.get("project_id") or "") != (pid or ""):
        raise HTTPException(404, "任务不存在")
    if current and (etype == "cli_task_start" or current["status"] != "running"):
        return {"ok": True}
    if etype == "cli_task_start":
        _cli_task_add(task_id, data.get("title", task_id), "run_command", project_id=pid or "",
                      session_key=data.get("session_key", ""),
                      session_label=data.get("session_label", ""))

    elif etype == "cli_task_line":
        t = _CLI_TASKS.get(task_id)
        if t:
            t["output_lines"].append(data.get("line", ""))
            if len(t["output_lines"]) > 2000:
                t["output_lines"] = t["output_lines"][-2000:]
            out_text = "\n".join(t["output_lines"][-500:])
            asyncio.create_task(_cli_task_db_upsert(
                task_id, t["title"], t["tool"], t["status"],
                out_text, int(t.get("duration_ms") or 0), t["created_at"],
                t.get("project_id", ""), t.get("session_key", ""), t.get("session_label", ""),
            ))

    elif etype == "cli_task_done":
        dur_ms = int(data.get("duration_s", 0) * 1000)
        ok = data.get("status", "success") == "success"
        t = _CLI_TASKS.get(task_id)
        if t:
            out_text = "\n".join(t.get("output_lines") or [])
            _cli_task_finish(task_id, out_text, dur_ms, ok)
        else:
            try:
                await cli_tasks_repo.finish_running(db, "success" if ok else "error", dur_ms, now_iso(), task_id, pid or "")
            except Exception:
                logger.debug("CLI 历史状态无法更新", exc_info=True)

    # 推 SSE 到前端
    channel = f"project:{pid}" if pid else "global"
    await event_manager.publish(channel, etype, data)

    return {"ok": True}
