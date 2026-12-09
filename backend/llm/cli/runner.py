"""CLI 子进程的启动、取消与回收。调用方保留工单对应的登记表。"""
import asyncio
import logging
import subprocess
import sys

logger = logging.getLogger("llm")


async def create_background_process(*cmd, **kwargs):
    """启动后台 CLI；重定向标准流本身不会阻止 Windows 创建控制台。"""
    if no_window := getattr(subprocess, "CREATE_NO_WINDOW", 0):
        kwargs["creationflags"] = no_window
    return await asyncio.create_subprocess_exec(*cmd, **kwargs)


async def start_process(cmd, *, use_stdin, env, cwd):
    return await create_background_process(
        *cmd, stdin=asyncio.subprocess.PIPE if use_stdin else None,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        env=env, cwd=cwd, limit=16 * 1024 * 1024,
    )


async def kill_process_tree(proc):
    if proc is None or proc.returncode is not None:
        return
    pid = getattr(proc, "pid", None)
    if pid and sys.platform == "win32":
        try:
            killer = await create_background_process(
                "taskkill", "/F", "/T", "/PID", str(pid),
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            if await killer.wait() == 0:
                await asyncio.wait_for(proc.wait(), timeout=5)
                return
        except (OSError, TimeoutError) as exc:
            logger.debug("taskkill CLI pid=%s: %s", pid, exc)
    if proc.returncode is None:
        try:
            proc.kill()
            await asyncio.wait_for(proc.wait(), timeout=5)
        except ProcessLookupError:
            return
        except (OSError, TimeoutError) as exc:
            logger.warning("等待 CLI 进程退出失败: %s", exc)


async def finish_process(proc, *, finished_reading, kill):
    if proc.returncode is not None:
        return
    if finished_reading:
        try:
            await asyncio.wait_for(proc.wait(), timeout=2)
            return
        except TimeoutError:
            logger.warning("CLI 管道已结束但进程仍未退出，终止进程")
    await kill(proc)


async def next_item(queue, abort_event, timeout):
    """等待一项输出、用户停止或心跳时限。上层取消也会收回两个等待任务。"""
    if abort_event is not None and abort_event.is_set():
        return "aborted", None
    item = asyncio.create_task(queue.get())
    tasks = {item}
    if abort_event is not None:
        tasks.add(asyncio.create_task(abort_event.wait()))
    try:
        done, _ = await asyncio.wait(tasks, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        if abort_event is not None and abort_event.is_set():
            return "aborted", None
        return ("item", item.result()) if item in done else ("timeout", None)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def _await_cancelled(task) -> None:
    """取消旁路 waiter 时必须吞掉 CancelledError。

    `except Exception` 接不住它（3.8+ 是 BaseException）。漏出去会把
    正在等模型首包的 process_ticket 一并取消，界面只剩「调用模型」占位。
    """
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    except Exception as exc:
        logger.debug("CLI 等待任务已结束: %s", exc)
