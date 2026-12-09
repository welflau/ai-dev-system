"""纯 stream-json 解析，不读进程、不写数据库，也不发布事件。"""
from __future__ import annotations

import json
from typing import Any, Dict, Optional


def normalize_cli_usage(obj: dict) -> Optional[Dict[str, Any]]:
    """从 CLI stream-json 的 result 行里抽 token 用量。

    `--output-format stream-json` 的结尾 result 行带 usage 和 total_cost_usd：
      {"type":"result","usage":{"input_tokens":12,"output_tokens":34,
                                "cache_read_input_tokens":5678,...},
       "total_cost_usd":0.0123, "duration_ms":8123}
    以前这些字段读完就丢，CLI 模式落库的 token 一律是 NULL。

    cache_read/cache_creation 算进 input：计费和上下文占用上它们都是真实输入，
    只记 input_tokens 会把一次几万 token 的调用记成十几个。
    """
    raw = obj.get("usage")
    if not isinstance(raw, dict):
        return None

    def _i(key: str) -> int:
        try:
            return int(raw.get(key) or 0)
        except (TypeError, ValueError):
            return 0

    inp = _i("input_tokens") + _i("cache_read_input_tokens") + _i("cache_creation_input_tokens")
    out = _i("output_tokens")
    if not inp and not out:
        return None
    usage: Dict[str, Any] = {"input_tokens": inp, "output_tokens": out}
    # CLI 自己报的价按原样带上：它知道真实单价，比 _calc_cost_usd 的粗估准
    cost = obj.get("total_cost_usd")
    if isinstance(cost, (int, float)) and cost > 0:
        usage["cost_usd"] = round(float(cost), 6)
    return usage


_RESUME_FAILURES = ("no conversation found", "conversation not found", "session not found", "invalid session")


def _text(value) -> str:
    return value if isinstance(value, str) else ""


def _blocks(frame):
    message = frame.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []


def _assistant_events(frame, text_so_far):
    events = []
    for block in _blocks(frame):
        if block.get("type") == "tool_use":
            events.append(("tool_start", {
                "tool_use_id": block.get("id", ""), "name": block.get("name", ""),
                "input": block.get("input", {}),
            }))
        elif block.get("type") == "text":
            chunk = _text(block.get("text"))
            if chunk.startswith(text_so_far) and len(chunk) > len(text_so_far):
                events.append(("text", chunk[len(text_so_far):]))
                text_so_far = chunk
            elif chunk and chunk not in text_so_far:
                events.append(("text", chunk))
                text_so_far += chunk
    return events


def _tool_results(frame):
    events = []
    for block in _blocks(frame):
        if block.get("type") != "tool_result":
            continue
        content = block.get("content")
        if isinstance(content, list):
            result = "".join(_text(c.get("text")) for c in content
                             if isinstance(c, dict) and c.get("type") == "text")
        else:
            result = _text(content)
        events.append(("tool_result", {"tool_use_id": block.get("tool_use_id", ""), "result": result[:50000]}))
    return events


def parse_stream_line(line: str, text_so_far: str, resume_session_id: str | None = None):
    """返回按到达顺序的队列事件和可选用量；非 JSON 对象返回 None。"""
    try:
        frame = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(frame, dict):
        return None
    kind = frame.get("type")
    events, usage = [], None
    if kind == "stream_event":
        event = frame.get("event")
        if isinstance(event, dict) and event.get("type") == "content_block_delta":
            delta = event.get("delta")
            if isinstance(delta, dict):
                key = {"text_delta": "text", "thinking_delta": "thinking"}.get(_text(delta.get("type")))
                if key and (payload := _text(delta.get(key))):
                    events.append((key, payload))
    elif kind == "assistant":
        events = _assistant_events(frame, text_so_far)
    elif kind == "thinking" and frame.get("subtype") == "delta":
        if payload := _text(frame.get("text")):
            events.append(("thinking", payload))
    elif kind == "user":
        events = _tool_results(frame)
    elif kind == "system" and frame.get("subtype") == "init":
        if session := _text(frame.get("session_id")):
            events.append(("session_id", session))
    elif kind == "error" or kind == "result":
        if kind == "result":
            usage = normalize_cli_usage(frame)
        if kind == "error" or frame.get("is_error"):
            if kind == "error":
                error = _text(frame.get("error")) or _text(frame.get("message"))
            else:
                errors = frame.get("errors")
                error = _text(frame.get("result")) or (_text(errors[0]) if isinstance(errors, list) and errors else "")
            error = error or "未知错误"
            if resume_session_id and any(phrase in error.lower() for phrase in _RESUME_FAILURES):
                events.append(("resume_failed", resume_session_id))
            elif not text_so_far:
                events.append(("text", f"[CLI错误] {error[:300]}"))
        elif not text_so_far and (result := _text(frame.get("result"))):
            events.append(("text", result))
    return events, usage
