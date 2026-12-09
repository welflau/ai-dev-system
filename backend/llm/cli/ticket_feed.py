"""给工单页面发送 CLI 增量和心跳。通知失败不能截断聊天调用方的输出。"""
import logging
import time

import database
import events
from utils import now_iso

logger = logging.getLogger("llm")


class TicketFeed:
    def __init__(self, context, append):
        self.context = context
        self.append = append
        self.chunks = []
        self.size = 0
        self.last_heartbeat = 0.0

    async def heartbeat(self):
        tid = self.context.ticket_id
        now = time.monotonic()
        if tid and now - self.last_heartbeat >= 20:
            self.last_heartbeat = now
            try:
                await database.db.update("tickets", {"updated_at": now_iso()}, "id = ?", (tid,))
            except Exception as exc:
                logger.warning("CLI 工单 %s 心跳失败: %s", tid, exc)

    async def add(self, kind, chunk):
        if not (self.context.ticket_id and self.context.project_id and chunk):
            return
        self.chunks.append(chunk)
        self.size += len(chunk)
        if self.size >= 60:
            await self._publish(kind)

    async def flush(self):
        if self.chunks and self.context.ticket_id and self.context.project_id:
            await self._publish(None)

    async def _publish(self, kind):
        tid = self.context.ticket_id
        delta = "".join(self.chunks)
        self.chunks.clear()
        self.size = 0
        if kind is None:
            delta += "\n"
        event = {"ticket_id": tid, "agent": self.context.agent_type or "Agent", "delta": delta}
        event.update({"done": True} if kind is None else {"kind": kind})
        self.append(tid, delta)
        try:
            await events.event_manager.publish_to_project(self.context.project_id, "ticket_llm_token", event)
        except Exception as exc:
            logger.warning("CLI 工单 %s 增量通知失败: %s", tid, exc)
