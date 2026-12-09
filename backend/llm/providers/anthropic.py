"""通过 anthropic 协议发送普通消息和工具请求。"""
import json
import logging
from typing import Any, AsyncGenerator, Dict, List, Optional

import httpx

from llm.protocol import _model_supports_thinking

logger = logging.getLogger("llm")


class AnthropicProviderMixin:
    def _anthropic_headers(self) -> Dict[str, str]:
        return {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }

    def _to_anthropic_payload(
        self,
        messages: List[Dict[str, str]],
        temperature: float,
        max_tokens: int,
    ) -> Dict[str, Any]:
        """将通用 messages 转换为 Anthropic Messages API payload"""
        system_text = ""
        user_messages = []
        for msg in messages:
            if msg["role"] == "system":
                # system content 只支持字符串
                content = msg["content"]
                system_text += (content if isinstance(content, str) else str(content)) + "\n"
            else:
                # content 可能是字符串（普通消息）或 list（vision blocks）—— 直接透传
                user_messages.append(msg)
        # Anthropic 要求至少有一条 user 消息
        if not user_messages:
            user_messages = [{"role": "user", "content": "Hello"}]
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": user_messages,
            "max_tokens": max_tokens,
        }
        if temperature is not None:
            payload["temperature"] = temperature
        if system_text.strip():
            payload["system"] = system_text.strip()
        return payload

    async def _call_anthropic(
        self,
        messages: List[Dict[str, str]],
        temperature: float,
        max_tokens: int,
    ) -> tuple:
        """调用 Anthropic Messages API，返回 (response_text, usage_dict)"""
        url = f"{self.base_url}/v1/messages"
        payload = self._to_anthropic_payload(messages, temperature, max_tokens)

        for attempt in range(self.max_retries):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    resp = await client.post(
                        url, headers=self._anthropic_headers(), json=payload
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    # Anthropic 格式：content[0].text
                    content_blocks = data.get("content", [])
                    texts = [
                        b["text"] for b in content_blocks if b.get("type") == "text"
                    ]
                    text = "".join(texts) if texts else ""
                    usage = data.get("usage", {})
                    return text, {
                        "input_tokens": usage.get("input_tokens"),
                        "output_tokens": usage.get("output_tokens"),
                    }
            except Exception as e:
                if attempt == self.max_retries - 1:
                    logger.error("Anthropic 调用失败 (attempt %d/%d): %s", attempt + 1, self.max_retries, e)
                    return self._fallback_response(messages), None
                logger.warning("Anthropic 调用重试 %d/%d: %s", attempt + 1, self.max_retries, e)

        return self._fallback_response(messages), None

    async def _call_anthropic_tools(
        self,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
        system: str,
        temperature: float,
        max_tokens: int,
    ) -> Optional[Dict[str, Any]]:
        """Anthropic tool use 调用，返回原始 API response dict"""
        url = f"{self.base_url}/v1/messages"

        # 过滤 system 消息到 system 字段
        sys_parts = [system] if system else []
        user_messages = []
        for msg in messages:
            if msg["role"] == "system":
                c = msg["content"]
                sys_parts.append(c if isinstance(c, str) else str(c))
            else:
                user_messages.append(msg)

        if not user_messages:
            user_messages = [{"role": "user", "content": "请开始工作。"}]

        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": user_messages,
            "max_tokens": max_tokens,
            "tools": tools,
        }
        if temperature is not None:
            payload["temperature"] = temperature
        if sys_parts:
            _sys_text = "\n".join(sys_parts).strip()
            _CACHE_MARKER = "<!--CACHE_BOUNDARY-->"
            if _CACHE_MARKER in _sys_text:
                _stable, _dynamic = _sys_text.split(_CACHE_MARKER, 1)
                payload["system"] = [
                    {"type": "text", "text": _stable.strip(),
                     "cache_control": {"type": "ephemeral"}},
                    {"type": "text", "text": _dynamic.strip()},
                ]
            else:
                payload["system"] = _sys_text

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(
                    url, headers=self._anthropic_headers(), json=payload
                )
                resp.raise_for_status()
                data = resp.json()
                usage = data.get("usage", {})
                return {
                    "stop_reason": data.get("stop_reason", ""),
                    "content": data.get("content", []),
                    "usage": usage,
                }
        except Exception as e:
            logger.error("Anthropic tool-use 调用失败: %s", e)
            return None

    async def _call_anthropic_tools_stream(
        self,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
        system: str,
        temperature: float,
        max_tokens: int,
        enable_thinking: bool = False,   # J-3 Extended Thinking
        thinking_budget: int = 8000,     # thinking token 预算（API 要求 >= 1024）
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """
        流式 Anthropic tool_use 调用。
        yield 事件：
          {"type": "text_delta",    "delta": "..."}
          {"type": "tool_use_block","id": "...", "name": "...", "input": {...}}
          {"type": "stop",          "stop_reason": "end_turn"|"tool_use", "usage": {...}}
          {"type": "error",         "message": "..."}
        """
        url = f"{self.base_url}/v1/messages"

        sys_parts = [system] if system else []
        user_messages = []
        for msg in messages:
            if msg["role"] == "system":
                c = msg["content"]
                sys_parts.append(c if isinstance(c, str) else str(c))
            else:
                user_messages.append(msg)
        if not user_messages:
            user_messages = [{"role": "user", "content": "请开始工作。"}]

        # J-3: Extended Thinking — 开启时不能传 temperature（API 限制）
        use_thinking = enable_thinking and _model_supports_thinking(self.model)
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": user_messages,
            "max_tokens": max_tokens + (thinking_budget if use_thinking else 0),
            "tools": tools,
            "stream": True,
        }
        if use_thinking:
            payload["thinking"] = {"type": "enabled", "budget_tokens": thinking_budget}
            # thinking 模式不支持 temperature 参数
        elif temperature is not None:
            payload["temperature"] = temperature
        if sys_parts:
            system_text = "\n".join(sys_parts).strip()
            # Prompt Cache：若 system 含 <!--CACHE_BOUNDARY-->，分成两块
            # 稳定部分（Rules + 项目基本信息 + Skills + 能力描述）加 cache_control
            # 动态部分（知识库 / 需求 / 工单 / 文件树）不缓存
            _CACHE_MARKER = "<!--CACHE_BOUNDARY-->"
            if _CACHE_MARKER in system_text:
                stable, dynamic = system_text.split(_CACHE_MARKER, 1)
                payload["system"] = [
                    {"type": "text", "text": stable.strip(),
                     "cache_control": {"type": "ephemeral"}},
                    {"type": "text", "text": dynamic.strip()},
                ]
            else:
                payload["system"] = system_text

        # 用于拼装 tool_use block 的 input JSON（流式时分片传来）
        _blocks: Dict[int, Dict] = {}  # index -> block
        _input_buf: Dict[int, str] = {}  # index -> partial json string
        _stop_reason = "end_turn"
        _usage: Dict = {}

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                async with client.stream(
                    "POST", url, headers=self._anthropic_headers(), json=payload
                ) as resp:
                    if resp.status_code != 200:
                        body = await resp.aread()
                        yield {"type": "error", "message": f"HTTP {resp.status_code}: {body[:200]}"}
                        return

                    async for raw_line in resp.aiter_lines():
                        if not raw_line.startswith("data: "):
                            continue
                        data_str = raw_line[6:].strip()
                        if not data_str or data_str == "[DONE]":
                            continue
                        try:
                            ev = json.loads(data_str)
                        except (TypeError, ValueError):
                            continue

                        etype = ev.get("type", "")

                        if etype == "content_block_start":
                            idx = ev["index"]
                            blk = ev.get("content_block", {})
                            _blocks[idx] = dict(blk)
                            if blk.get("type") == "tool_use":
                                _input_buf[idx] = ""
                            elif blk.get("type") == "thinking":
                                _input_buf[idx] = ""  # 用同一个 buf 收集 thinking 文本

                        elif etype == "content_block_delta":
                            idx = ev["index"]
                            delta = ev.get("delta", {})
                            dtype = delta.get("type", "")
                            if dtype == "text_delta":
                                yield {"type": "text_delta", "delta": delta.get("text", "")}
                            elif dtype == "input_json_delta":
                                _input_buf[idx] = _input_buf.get(idx, "") + delta.get("partial_json", "")
                            elif dtype == "thinking_delta":
                                # J-3: 流式推理文本，实时 yield（前端可选接收）
                                thinking_chunk = delta.get("thinking", "")
                                _input_buf[idx] = _input_buf.get(idx, "") + thinking_chunk
                                if thinking_chunk:
                                    yield {"type": "thinking_delta", "delta": thinking_chunk}

                        elif etype == "content_block_stop":
                            idx = ev["index"]
                            blk = _blocks.get(idx, {})
                            if blk.get("type") == "tool_use":
                                try:
                                    parsed_input = json.loads(_input_buf.get(idx, "{}") or "{}")
                                except Exception:
                                    parsed_input = {}
                                if not isinstance(parsed_input, dict):
                                    parsed_input = {}
                                yield {
                                    "type": "tool_use_block",
                                    "id": blk.get("id", f"tu_{idx}"),
                                    "name": blk.get("name", ""),
                                    "input": parsed_input,
                                }
                            elif blk.get("type") == "thinking":
                                # J-3: thinking block 完成，发送完整推理文本
                                thinking_text = _input_buf.get(idx, "")
                                if thinking_text:
                                    yield {"type": "thinking_done", "text": thinking_text}

                        elif etype == "message_delta":
                            _stop_reason = ev.get("delta", {}).get("stop_reason", "end_turn") or "end_turn"
                            _usage = ev.get("usage", {})

                        elif etype == "message_stop":
                            yield {"type": "stop", "stop_reason": _stop_reason, "usage": _usage}

        except Exception as e:
            logger.error("Anthropic 流式 tool-use 异常: %s", e)
            yield {"type": "error", "message": str(e)}
