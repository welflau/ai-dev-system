"""项目环境服务：只管理当前进程为该项目启动的子进程。"""
import os as _os
import time as _time
import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
from typing import Dict, Any, List

from fastapi import HTTPException
from database import db
from repositories import projects as project_repo
from events import event_manager
from project_launch import detect_launch_entries
from services.chat.cli_state import state
from services.chat.cli_tasks import _cli_task_add, _cli_task_finish, _cli_task_db_upsert, stop_managed

logger = logging.getLogger(__name__)
_CLI_TASKS = state.tasks
_find_bg_task_for_port = state.for_port


async def run_bg_command(req, *, port=0):
    """在 ADS 服务端常驻进程内托管启动后台服务/长命令，持续采集 stdout/stderr 并实时推送到后台任务面板。"""

    pid = req.project_id or ""
    task_id = "rc_" + uuid4().hex
    title = (req.title or req.command)[:80]
    channel = f"project:{pid}" if pid else "global"

    _cli_task_add(task_id, title, "run_command", project_id=pid, session_key="bg_services", session_label="常驻后台服务")
    await event_manager.publish(channel, "cli_task_start", {
        "task_id": task_id,
        "title": title,
        "tool": "run_command",
        "status": "running",
    })

    env = _os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    start_ts = _time.time()
    try:
        proc = await asyncio.create_subprocess_shell(
            req.command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            cwd=req.cwd or None,
            env=env,
        )
    except Exception as e:
        err_line = f"[启动失败] {e}"
        _cli_task_finish(task_id, err_line, 0, False)
        await event_manager.publish(channel, "cli_task_line", {"task_id": task_id, "line": err_line})
        await event_manager.publish(channel, "cli_task_done", {
            "task_id": task_id, "status": "error", "exit_code": -1, "duration_s": 0,
        })
        return {"ok": False, "task_id": task_id, "status": "error", "error": str(e)}

    state.processes[task_id] = proc
    state.owners[task_id] = pid
    if port:
        state.ports[task_id] = port

    async def _pump():
        t = _CLI_TASKS.get(task_id)
        try:
            assert proc.stdout is not None
            async for raw in proc.stdout:
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                if t and t["status"] == "cancelled":
                    continue
                if t is not None:
                    t["output_lines"].append(line)
                    if len(t["output_lines"]) > 2000:
                        t["output_lines"] = t["output_lines"][-2000:]
                    out_text = "\n".join(t["output_lines"][-500:])
                    await _cli_task_db_upsert(
                        task_id, t["title"], t["tool"], "running",
                        out_text, int((_time.time() - start_ts) * 1000), t["created_at"],
                        pid, t.get("session_key", ""), t.get("session_label", ""),
                    )
                await event_manager.publish(channel, "cli_task_line", {"task_id": task_id, "line": line})
        except Exception as exc:
            logger.debug("bg command pump err (%s): %s", task_id, exc)
        finally:
            try:
                rc = await proc.wait()
            except Exception:
                rc = -1
            state.forget(task_id)
            if not t or t["status"] != "cancelled":
                dur_s = round(_time.time() - start_ts, 1)
                ok = rc == 0
                out_text = "\n".join((t or {}).get("output_lines") or [])
                _cli_task_finish(task_id, out_text, dur_s * 1000, ok)
                await event_manager.publish(channel, "cli_task_done", {
                    "task_id": task_id,
                    "status": "success" if ok else "error",
                    "exit_code": rc,
                    "duration_s": dur_s,
                })

    asyncio.create_task(_pump())

    wait_s = max(0.5, min(float(req.startup_wait_s or 4.0), 15.0))
    elapsed = 0.0
    while elapsed < wait_s:
        if proc.returncode is not None:
            break
        await asyncio.sleep(0.25)
        elapsed += 0.25

    t = _CLI_TASKS.get(task_id) or {}
    tail = "\n".join((t.get("output_lines") or [])[-100:])
    running = proc.returncode is None
    return {
        "ok": running or proc.returncode == 0,
        "task_id": task_id,
        "pid": proc.pid,
        "status": "running" if running else ("success" if proc.returncode == 0 else "error"),
        "exit_code": proc.returncode,
        "stdout_tail": tail,
    }


async def _probe_local_port(port: int, timeout: float = 0.25) -> bool:
    """探测本机端口 (127.0.0.1 或 ::1) 是否处于监听状态。"""
    if not 0 < port <= 65535:
        return False
    for host in ("127.0.0.1", "::1"):
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout)
            try:
                writer.close()
                await writer.wait_closed()
            except (OSError, RuntimeError):
                pass
            return True
        except (OSError, TimeoutError):
            continue
    return False


async def get_project_env_services_status(project_id: str, ports: str = ""):
    """检测存量工程各启动入口端口是否已启动（无论在 ADS 后台任务还是外部终端启动）。"""
    port_list: List[int] = []
    for p in (ports or "").split(","):
        p = p.strip()
        if p.isdigit():
            val = int(p)
            if 0 < val <= 65535 and val not in port_list:
                port_list.append(val)

    if not port_list:
        try:
            row = await project_repo.find_repo_location(db, project_id)
            if row and row.get("git_repo_path"):
                info = await asyncio.to_thread(detect_launch_entries, Path(row["git_repo_path"]))
                for entry in info.get("launch_entries") or []:
                    ep = int(entry.get("port") or 0)
                    if ep > 0 and ep not in port_list:
                        port_list.append(ep)
        except Exception:
            pass

    results = await asyncio.gather(*[_probe_local_port(p) for p in port_list]) if port_list else []
    services: Dict[str, Any] = {}
    for p, listening in zip(port_list, results):
        bg_task = _find_bg_task_for_port(project_id, p)
        services[str(p)] = {
            "port": p,
            "running": bool(listening or bg_task),
            "port_listening": bool(listening),
            "in_ads_bg": bool(bg_task),
            "task_id": bg_task["task_id"] if bg_task else "",
            "task_title": bg_task["title"] if bg_task else "",
        }
    return {"ok": True, "services": services}


async def _kill_process_on_port(project_id, port, task_id=""):
    # 端口占用只用于显示。只有 ADS 实际启动且归属该项目的进程可以终止。
    tid = task_id or (_find_bg_task_for_port(project_id, port) or {}).get("task_id", "")
    if not tid or not await stop_managed(project_id, tid):
        return False
    if port:
        for _ in range(8):
            if not await _probe_local_port(port):
                break
            await asyncio.sleep(0.25)
    return True


async def start_project_env_service(project_id: str, req):
    """从破冰卡片或环境面板一键在 ADS 后台启动项目服务，并等待端口就绪。"""
    if req.port > 0 and req.force_restart:
        await _kill_process_on_port(project_id, req.port)
        if await _probe_local_port(req.port):
            raise HTTPException(409, "端口仍被占用，请在启动该服务的位置停止它")
    elif req.port > 0:
        if await _probe_local_port(req.port):
            bg_task = _find_bg_task_for_port(project_id, req.port)
            return {
                "ok": True,
                "already_running": True,
                "port": req.port,
                "running": True,
                "in_ads_bg": bool(bg_task),
                "task_id": bg_task["task_id"] if bg_task else "",
            }

    res = await run_bg_command(SimpleNamespace(
        command=req.command,
        cwd=req.cwd,
        project_id=project_id,
        title=req.title or req.command,
        startup_wait_s=2.0,
    ), port=req.port)
    task_id = res.get("task_id", "")
    proc = state.managed(project_id, task_id)

    port_ready = False
    if req.port > 0:
        for _ in range(16):
            if await _probe_local_port(req.port):
                port_ready = True
                break
            if proc is not None and proc.returncode is not None:
                break
            await asyncio.sleep(0.35)

    running = port_ready or (proc is not None and proc.returncode is None)
    if port_ready:
        try:
            repo_path = await project_repo.get_repo_path(db, project_id, missing="")
            if repo_path:
                from mcp_client import mcp_client
                asyncio.create_task(mcp_client.warmup_project_servers(repo_path))
        except Exception:
            pass
    return {
        **res,
        "port": req.port,
        "running": running,
        "port_listening": port_ready,
        "in_ads_bg": bool(proc is not None and proc.returncode is None),
    }


async def stop_project_env_service(project_id: str, req):
    """停止项目服务进程（Windows 下连同子进程树一并终止以释放端口）。"""
    if req.task_id and state.managed(project_id, req.task_id) is None:
        raise HTTPException(404, "托管任务不存在")
    stopped = await _kill_process_on_port(project_id, req.port, req.task_id)
    if req.task_id and not stopped:
        raise HTTPException(409, "未能停止托管进程")
    still_running = await _probe_local_port(req.port) if req.port > 0 else False
    return {"ok": not still_running, "task_id": req.task_id, "running": still_running}
