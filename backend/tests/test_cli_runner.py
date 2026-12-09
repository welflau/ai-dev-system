"""验证进程关闭与等待竞态，只使用受控的内存假进程。"""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from llm.cli import runner

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("taskkill_code", [0, 1])
async def test_windows_tree_cleanup_waits_and_falls_back(monkeypatch, taskkill_code):
    monkeypatch.setattr(runner, "sys", SimpleNamespace(platform="win32"))
    spawn = AsyncMock(return_value=SimpleNamespace(wait=AsyncMock(return_value=taskkill_code)))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    proc = SimpleNamespace(pid=12, returncode=None, wait=AsyncMock(return_value=0), kill=Mock())
    await runner.kill_process_tree(proc)
    assert spawn.await_args.args == ("taskkill", "/F", "/T", "/PID", "12")
    assert proc.kill.call_count == int(taskkill_code != 0)
    proc.wait.assert_awaited_once()


async def test_wait_timeout_after_eof_reaps_still_running_child():
    proc = SimpleNamespace(returncode=None, wait=AsyncMock(side_effect=TimeoutError))
    kill = AsyncMock()
    await runner.finish_process(proc, finished_reading=True, kill=kill)
    kill.assert_awaited_once_with(proc)


async def test_cancel_wait_releases_queue_consumer():
    waiting = asyncio.Event()
    class ObservableQueue(asyncio.Queue):
        async def get(self):
            waiting.set()
            return await super().get()
    queue = ObservableQueue()
    abort = asyncio.Event()
    task = asyncio.create_task(runner.next_item(queue, abort, 5))
    await waiting.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await queue.put("next")
    await asyncio.sleep(0)
    assert await runner.next_item(queue, abort, 0.5) == ("item", "next")
    abort.set()
    assert await runner.next_item(queue, abort, 0.5) == ("aborted", None)
