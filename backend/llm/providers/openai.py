"""通过 openai 协议发送普通消息和工具请求。"""
import json
import logging
from typing import Any, Dict, List, Optional

import httpx

from llm.protocol import schemas_to_openai_tools

logger = logging.getLogger("llm")


class OpenAIProviderMixin:
    def _openai_headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    async def _call_openai(
        self,
        messages: List[Dict[str, str]],
        temperature: float,
        max_tokens: int,
    ) -> tuple:
        """调用 OpenAI 兼容 API，返回 (response_text, usage_dict)"""
        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        for attempt in range(self.max_retries):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    resp = await client.post(
                        url, headers=self._openai_headers(), json=payload
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    text = data["choices"][0]["message"]["content"]
                    usage = data.get("usage", {})
                    return text, {
                        "input_tokens": usage.get("prompt_tokens"),
                        "output_tokens": usage.get("completion_tokens"),
                    }
            except Exception as e:
                if attempt == self.max_retries - 1:
                    logger.error("OpenAI 调用失败 (attempt %d/%d): %s", attempt + 1, self.max_retries, e)
                    return self._fallback_response(messages), None
                logger.warning("OpenAI 调用重试 %d/%d: %s", attempt + 1, self.max_retries, e)

        return self._fallback_response(messages), None

    async def _call_openai_tools(
        self,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
        system: str,
        temperature: float,
        max_tokens: int,
    ) -> Optional[Dict[str, Any]]:
        """OpenAI function calling，将结果转换为 Anthropic 格式的 content blocks"""
        url = f"{self.base_url}/chat/completions"

        oai_messages = []
        if system:
            oai_messages.append({"role": "system", "content": system})

        # 将 Anthropic-style history 转回 OpenAI-style
        for msg in messages:
            role = msg["role"]
            content = msg["content"]
            if role == "system":
                oai_messages.append({"role": "system", "content": content if isinstance(content, str) else str(content)})
            elif role == "assistant":
                if isinstance(content, list):
                    # content blocks → tool_calls / text
                    text_parts = []
                    tool_calls_oai = []
                    for block in content:
                        if block.get("type") == "text":
                            text_parts.append(block.get("text", ""))
                        elif block.get("type") == "tool_use":
                            tool_calls_oai.append({
                                "id": block.get("id", ""),
                                "type": "function",
                                "function": {
                                    "name": block.get("name", ""),
                                    "arguments": json.dumps(block.get("input", {})),
                                },
                            })
                    oai_msg: Dict[str, Any] = {"role": "assistant", "content": " ".join(text_parts) or None}
                    if tool_calls_oai:
                        oai_msg["tool_calls"] = tool_calls_oai
                    oai_messages.append(oai_msg)
                else:
                    oai_messages.append({"role": "assistant", "content": content})
            elif role == "user":
                if isinstance(content, list):
                    # tool_result blocks
                    for block in content:
                        if block.get("type") == "tool_result":
                            oai_messages.append({
                                "role": "tool",
                                "tool_call_id": block.get("tool_use_id", ""),
                                "content": block.get("content", ""),
                            })
                else:
                    oai_messages.append({"role": "user", "content": content})

        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": oai_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "tools": schemas_to_openai_tools(tools),
            "tool_choice": "auto",
        }

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(
                    url, headers=self._openai_headers(), json=payload
                )
                resp.raise_for_status()
                data = resp.json()

            choice = data["choices"][0]
            oai_msg = choice["message"]
            finish_reason = choice.get("finish_reason", "")

            # 转换为 Anthropic content blocks 格式（统一内部表示）
            content_blocks: List[Dict[str, Any]] = []
            if oai_msg.get("content"):
                content_blocks.append({"type": "text", "text": oai_msg["content"]})
            for tc in (oai_msg.get("tool_calls") or []):
                fn = tc.get("function", {})
                try:
                    inp = json.loads(fn.get("arguments", "{}"))
                except Exception:
                    inp = {}
                content_blocks.append({
                    "type": "tool_use",
                    "id": tc.get("id", ""),
                    "name": fn.get("name", ""),
                    "input": inp,
                })

            stop_reason = "tool_use" if oai_msg.get("tool_calls") else "end_turn"
            usage = data.get("usage") or {}
            return {
                "stop_reason": stop_reason,
                "content": content_blocks,
                # 必须回填 token 用量：Budget 的「原地踏步」检测靠每轮增量，
                # 缺 usage 会被当成连续 0 增量误判空转、第 3 轮掐断对话（HY 实测触发）
                "usage": {
                    "input_tokens":  usage.get("prompt_tokens", 0) or 0,
                    "output_tokens": usage.get("completion_tokens", 0) or 0,
                },
            }
        except Exception as e:
            logger.error("OpenAI tool-use 调用失败: %s", e)
            return None
