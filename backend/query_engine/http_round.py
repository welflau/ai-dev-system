"""解码一轮 HTTP 模型输出，保留回填给下一轮的原始工具参数。"""
from contextlib import aclosing
from dataclasses import dataclass, field
import logging

from query_engine.events import ErrorEvent, TextDeltaEvent, ThinkingDeltaEvent, ThinkingDoneEvent

logger = logging.getLogger(__name__)


@dataclass
class HttpRound:
    text: list[str] = field(default_factory=list)
    calls: list[dict] = field(default_factory=list)
    tokens: int = 0
    stop_reason: str = "end_turn"

    def history_entry(self):
        content = [{"type": "text", "text": delta} for delta in self.text]
        content.extend({"type": "tool_use", "id": call["id"], "name": call["name"], "input": call["input"]}
                       for call in self.calls)
        return {"role": "assistant", "content": content}

    async def read(self, llm, messages, tools, system, *, enable_thinking, thinking_budget):
        try:
            # Accept older external QueryEngine clients during migration to the public protocol.
            read = getattr(llm, "stream_tool_round", None) or llm._iter_tool_chunks
            stream = read(messages, tools, system, temperature=0.7, max_tokens=4000,
                          enable_thinking=enable_thinking, thinking_budget=thinking_budget)
            async with aclosing(stream):
                async for chunk in stream:
                    kind = chunk.get("type")
                    if kind == "text_delta":
                        self.text.append(chunk["delta"])
                        yield TextDeltaEvent(delta=chunk["delta"])
                    elif kind == "thinking_delta":
                        yield ThinkingDeltaEvent(delta=chunk["delta"])
                    elif kind == "thinking_done":
                        yield ThinkingDoneEvent(text=chunk["text"])
                    elif kind == "tool_use_block":
                        self.calls.append(chunk)
                    elif kind == "stop":
                        usage = chunk.get("usage", {})
                        self.tokens = (usage.get("input_tokens") or 0) + (usage.get("output_tokens") or 0)
                        self.stop_reason = chunk.get("stop_reason") or "end_turn"
                    elif kind == "error":
                        yield ErrorEvent(message=chunk.get("message", "LLM 错误"))
                        return
        except Exception as exc:
            logger.error("QueryEngine LLM 调用异常: %s", exc)
            yield ErrorEvent(message=str(exc))
