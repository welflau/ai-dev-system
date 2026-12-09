"""工单到在途 CLI 进程、中断事件和停止标记的映射。"""
import asyncio
from dataclasses import dataclass
import logging

logger = logging.getLogger("llm")


@dataclass
class TicketProcesses:
    live: dict
    aborted: set
    events: dict

    def abort_event(self, ticket_id: str):
        if not ticket_id:
            return None
        ev = self.events.get(ticket_id)
        if ev is None:
            ev = asyncio.Event()
            self.events[ticket_id] = ev
            if ticket_id in self.aborted:
                ev.set()
        return ev


    def register(self, proc, tid: str) -> None:
        if not tid or proc is None:
            return
        bucket = self.live.setdefault(tid, [])
        if proc not in bucket:
            bucket.append(proc)
        self.abort_event(tid)


    def has_live(self, ticket_id: str) -> bool:
        """该工单是否还有未退出的 CLI 子进程（轮询用来避免 30s 再派一发）。"""
        if not ticket_id:
            return False
        bucket = self.live.get(ticket_id) or []
        live = [p for p in bucket if p is not None and getattr(p, "returncode", None) is None]
        if live:
            self.live[ticket_id] = live
            return True
        self.live.pop(ticket_id, None)
        return False


    def unregister(self, proc, tid: str) -> None:
        if proc is None:
            return
        keys = [tid] if tid else list(self.live.keys())
        for k in keys:
            bucket = self.live.get(k) or []
            if proc in bucket:
                bucket.remove(proc)
            if not bucket:
                self.live.pop(k, None)


    def clear_abort(self, ticket_id: str) -> None:
        """新一轮 process_ticket 开始时清掉上一轮的停止标记。"""
        if not ticket_id:
            return
        self.aborted.discard(ticket_id)
        self.events.pop(ticket_id, None)


    def was_aborted(self, tid: str) -> bool:
        return bool(tid) and tid in self.aborted


    async def abort(self, ticket_id: str, kill) -> int:
        """杀掉该工单在途 CLI。先打 aborted 标记，再杀进程。返回尝试终止的进程数。"""
        if not ticket_id:
            return 0
        self.aborted.add(ticket_id)
        ev = self.abort_event(ticket_id)
        if ev is not None:
            ev.set()
        procs = list(self.live.pop(ticket_id, []) or [])
        n = 0
        for proc in procs:
            try:
                await kill(proc)
                n += 1
            except Exception as e:
                logger.warning("abort_ticket_cli 终止失败 ticket=%s: %s", ticket_id[:12], e)
        if n:
            logger.info("🛑 已终止工单 %s 的 %d 个 CLI 进程", ticket_id[:12], n)
        else:
            logger.info("🛑 工单 %s 无登记中的 CLI 进程（已标记 aborted）", ticket_id[:12])
        return n
