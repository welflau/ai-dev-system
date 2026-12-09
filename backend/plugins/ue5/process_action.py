"""UE 工具的进程所有权、日志转发和管道读取；不同工具只负责解释输出。"""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
import logging
import os
from pathlib import Path
import signal
import subprocess
import threading
import time

from actions.base import ActionBase
from git_manager import git_manager

log = logging.getLogger(__name__)
_NATIVE_PROCESS = subprocess.Popen


async def notify(callback, message):
    if callback is not None:
        try:
            await callback(message)
        except Exception:
            log.debug("UE 输出接收方不可用", exc_info=True)


class ToolOutput:
    def __init__(self, proc, *, trim=False):
        self.proc = proc
        self.trim = trim
        self.loop = asyncio.get_running_loop()
        self.queue = asyncio.Queue()
        self.eof = object()
        self.reader = threading.Thread(target=self._read, daemon=True)

    def _send(self, item):
        try:
            self.loop.call_soon_threadsafe(self.queue.put_nowait, item)
            return True
        except RuntimeError:  # 进程关闭后，事件循环可能已经退出。
            return False

    def _read(self):
        try:
            for line in self.proc.stdout:
                if not self._send(line.rstrip() if self.trim else line.rstrip("\r\n")):
                    break
        finally:
            self._send(self.eof)

    async def collect(self, deadline, lines, *sinks):
        """EOF 返回 True；总时限到达返回 False。暂时没有输出时继续等。"""
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                line = await asyncio.wait_for(self.queue.get(), min(5.0, remaining))
            except asyncio.TimeoutError:
                continue
            if line is self.eof:
                return True
            lines.append(line)
            for sink in sinks:
                await notify(sink, line)
        return False

    async def wait(self, seconds):
        return await asyncio.to_thread(self.proc.wait, timeout=seconds)

    def _stop(self, seconds):
        proc = self.proc
        if proc.poll() is not None:
            return
        try:
            # 只为本 helper 启动且仍存活的原生子进程收树。不按进程名搜索。
            native = isinstance(_NATIVE_PROCESS, type) and isinstance(proc, _NATIVE_PROCESS)
            if native and os.name == "nt":
                exe = Path(os.environ["SystemRoot"]) / "System32" / "taskkill.exe"
                subprocess.run([str(exe), "/T", "/F", "/PID", str(proc.pid)], check=True,
                               capture_output=True, timeout=seconds, creationflags=subprocess.CREATE_NO_WINDOW)
            elif native and os.getpgid(proc.pid) == proc.pid:
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except (OSError, KeyError, subprocess.SubprocessError):
            if proc.poll() is None:
                proc.kill()
        proc.wait(timeout=seconds)

    async def stop(self, seconds=5):
        try:
            await asyncio.to_thread(self._stop, seconds)
        except (OSError, subprocess.SubprocessError):
            log.warning("未能在期限内回收 UE 子进程", exc_info=True)


@dataclass(frozen=True)
class ProcessOutcome:
    lines: list[str]
    exit_code: int
    timed_out: bool
    duration_ms: int

    @property
    def text(self):
        return "\n".join(self.lines)


class UEProcessAction(ActionBase):
    @staticmethod
    def log_sink(logger, callback):
        async def emit(message):
            logger.info(message)
            await notify(callback, message)
        return emit

    @staticmethod
    async def locate_uproject(context, emit, tag):
        path = context.get("uproject_path") or context.get("uproject")
        project_id = context.get("project_id")
        if path or not project_id:
            return path
        try:
            repo = git_manager._repo_path(project_id)
            await emit(f"[{tag}] 自动探测 .uproject @ {repo}")
            candidates = sorted(p for p in Path(repo).glob("*.uproject") if p.is_file()) if repo else []
        except (OSError, ValueError, TypeError) as exc:
            await emit(f"[{tag}] 自动探测 .uproject 异常: {exc}")
            return None
        if candidates:
            await emit(f"[{tag}] 已定位 .uproject: {candidates[0]}")
            return str(candidates[0])
        await emit(f"[{tag}] 仓库内无 .uproject 文件")
        return None

    @staticmethod
    def spawn(command, **options):
        if os.name != "nt":
            options["start_new_session"] = True
        return subprocess.Popen(command, **options)

    @classmethod
    def spawn_tool(cls, command):
        return cls.spawn(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, encoding="utf-8", errors="replace")

    async def collect_process(self, proc, started, timeout, wait_limit, started_log, *sinks):
        """EOF 只是管道关闭；子进程未在剩余时间退出也按超时收尾。"""
        lines = []
        deadline = started + timeout
        async with self.output_of(proc) as output:
            await started_log()
            complete = await output.collect(deadline, lines, *sinks)
            if complete:
                try:
                    await output.wait(max(0, min(wait_limit, deadline - time.monotonic())))
                except subprocess.TimeoutExpired:
                    complete = False
            if not complete:
                await output.stop()
        rc = proc.returncode if complete and proc.returncode is not None else -1
        return ProcessOutcome(lines, rc, not complete, int((time.monotonic() - started) * 1000))

    @staticmethod
    @asynccontextmanager
    async def output_of(proc, *, trim=False):
        output = ToolOutput(proc, trim=trim)
        output.reader.start()
        try:
            yield output
        except BaseException:
            await output.stop()
            raise
        finally:
            await asyncio.to_thread(output.reader.join, 2)
