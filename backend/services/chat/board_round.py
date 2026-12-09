"""会议一轮中的成员、直播增量和黑板更新，固定轮数与 PM 两种会议共用。"""
import asyncio
from dataclasses import dataclass, field
import logging

from anyio import CancelScope
from services.chat.agent_reply import split_reply
from services.chat.blackboard_sections import apply_board_writes

logger = logging.getLogger(__name__)
NO_PUBLIC_REPLY = "（本轮未给出观点）"


async def member_stream(targets, call):
    """按到达顺序交付增量，按点名顺序交付最终回答；退出时收回全部成员任务。"""
    queue = asyncio.Queue()
    done = object()

    async def member(name):
        try:
            return await call(name, queue)
        except Exception:
            logger.warning("会议成员 %s 回复失败", name, exc_info=True)
            return name, None
        finally:
            queue.put_nowait(done)

    tasks = [asyncio.create_task(member(name)) for name in targets]
    try:
        remaining = len(tasks)
        while remaining:
            frame = await queue.get()
            if frame is done:
                remaining -= 1
            else:
                yield "delta", frame
        yield "results", [task.result() for task in tasks]
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        with CancelScope(shield=True):
            await asyncio.gather(*tasks, return_exceptions=True)


@dataclass
class Discussion:
    project_id: str
    session_id: str
    turn_id: str
    agents: dict
    save_message: object
    save_board: object
    transcript: list = field(default_factory=list)
    has_public_reply: bool = False

    async def receive(self, board, number, results):
        changed = set()
        for name, data in results:
            public, thought, writes = split_reply(data)
            public = public or NO_PUBLIC_REPLY
            if public != NO_PUBLIC_REPLY:
                self.has_public_reply = True
            identity = {"agent": name, "emoji": self.agents[name]["emoji"], "color": self.agents[name]["color"]}
            if thought:
                yield "agent_thought", {**identity, "round": number, "thought": thought}
            yield "agent_message", {**identity, "round": number, "content": public}
            self.transcript.append(f"[{name}] {public}")
            thinking = [{"round": number, "reasoning": thought, "steps": [],
                         "events": [{"type": "thinking", "text": thought}]}] if thought else None
            try:
                await self.save_message(self.project_id, "assistant", public,
                                        action={"type": "group_agent_reply", **identity, "thought": thought},
                                        session_id=self.session_id, turn_id=self.turn_id, speaker=name,
                                        kind="utterance", thinking=thinking)
            except Exception:
                logger.warning("会议成员 %s 的发言保存失败", name, exc_info=True)
            changed.update(apply_board_writes(board, name, writes))
        await self.save_board(board)
        yield "board_update", {"board": board, "round": number, "changed_sections": sorted(changed)}
