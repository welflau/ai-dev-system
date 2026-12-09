"""会话通知状态：思考日志按会话排队，全局工具卡只取一次。"""
import asyncio
from contextlib import contextmanager
from dataclasses import dataclass, field
import logging

logger = logging.getLogger("chat")


@dataclass
class Notifications:
    queues: dict[str, asyncio.Queue] = field(default_factory=dict)
    cards: dict[str, dict] = field(default_factory=dict)
    _readers: dict[asyncio.Queue, int] = field(default_factory=dict)

    def queue(self, session_id: str) -> asyncio.Queue:
        if session_id not in self.queues:
            self.queues[session_id] = asyncio.Queue()
        return self.queues[session_id]

    def forget(self, session_id: str) -> None:
        self.queues.pop(session_id, None)

    def open_reader(self, session_id: str):
        # 响应刚建立时生产者就可写入结束标记；真正开始消费才计为活跃读者。
        self.queue(session_id)
        return self._reading(session_id)

    @contextmanager
    def _reading(self, session_id: str):
        queue = self.queue(session_id)
        self._readers[queue] = self._readers.get(queue, 0) + 1
        try:
            yield queue
        finally:
            self._readers[queue] -= 1
            if not self._readers[queue]:
                del self._readers[queue]
                if self.queues.get(session_id) is queue:
                    self.forget(session_id)

    def stash(self, session_id: str, action: dict) -> None:
        sid = (session_id or "").strip() or "default"
        self.cards[sid] = action
        logger.info("全局 MCP action 已暂存 session=%s type=%s", sid, action.get("type"))

    def pop(self, session_id: str) -> dict | None:
        sid = (session_id or "").strip() or "default"
        action = self.cards.pop(sid, None)
        if action is None and sid != "default":
            action = self.cards.pop("default", None)
        return action


state = Notifications()
