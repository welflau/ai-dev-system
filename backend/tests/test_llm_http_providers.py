"""在 HTTP 传输边界回放供应商响应；不需要账号或网络。"""
import json

import httpx
import pytest

from llm_client import LLMClient, _calc_cost_usd


@pytest.fixture
def provider(monkeypatch):
    client_class = httpx.AsyncClient

    def setup(mode, *responses):
        requests = []
        replies = iter(responses)

        def handle(request):
            requests.append((request.url.path, json.loads(request.content)))
            return next(replies)

        transport = httpx.MockTransport(handle)
        monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client_class(transport=transport, **kw))
        client = LLMClient({"api_format": mode, "model": "claude-sonnet-4", "max_retries": 2,
                            "base_url": "https://offline.invalid"})
        client.api_key = ""
        return client, requests
    return setup


@pytest.mark.parametrize("mode", ["anthropic", "openai"])
@pytest.mark.asyncio
async def test_retry_and_normalise_plain_reply(provider, mode):
    anth = mode == "anthropic"
    usage = {"input_tokens": 7, "output_tokens": 3}
    content = ({"content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}], "usage": usage}
               if anth else {"choices": [{"message": {"content": "ab"}}],
                             "usage": {"prompt_tokens": 7, "completion_tokens": 3}})
    client, requests = provider(mode, httpx.Response(503), httpx.Response(200, json=content))
    messages = [{"role": "system", "content": "outline"}, {"role": "user", "content": "story"}]
    call = client._call_anthropic if anth else client._call_openai
    assert await call(messages, 0.3, 80) == ("ab", usage)
    assert len(requests) == 2 and requests[0] == requests[1]
    path, body = requests[0]
    assert path == ("/v1/messages" if anth else "/chat/completions")
    assert body["messages"] == (messages[1:] if anth else messages)
    assert body.get("system") == ("outline" if anth else None)


@pytest.mark.asyncio
async def test_openai_tool_history_and_budget(provider):
    choice = {"message": {"content": None, "tool_calls": [{
        "id": "next", "function": {"name": "read", "arguments": "{\"n\":2}"}}]}}
    client, requests = provider("openai", httpx.Response(200, json={
        "choices": [choice], "usage": {"prompt_tokens": 20, "completion_tokens": 8}}))
    schema = {"name": "read", "description": "Read notes", "input_schema": {"type": "object"}}
    history = [{"role": "assistant", "content": [{"type": "tool_use", "id": "old", "name": "read", "input": {}}]},
               {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "old", "content": "note"}]}]
    result = await client._call_openai_tools(history, [schema], "guide", 0, 120)
    assert result == {"stop_reason": "tool_use", "content": [
        {"type": "tool_use", "id": "next", "name": "read", "input": {"n": 2}}],
        "usage": {"input_tokens": 20, "output_tokens": 8}}
    body = requests[0][1]
    assert body["messages"][-1] == {"role": "tool", "tool_call_id": "old", "content": "note"}
    assert body["tools"] == [{"type": "function", "function": {
        "name": "read", "description": "Read notes", "parameters": {"type": "object"}}}]


@pytest.mark.asyncio
async def test_anthropic_stream_tool_and_cache_boundary(provider):
    frames = [
        {"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": "s", "name": "read"}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": "{\"n\":"}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": "1}"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 3}},
        {"type": "message_stop"},
    ]
    stream = "\n\n".join("data: " + json.dumps(frame) for frame in frames)
    client, requests = provider("anthropic", httpx.Response(200, text=stream))
    events = [e async for e in client._call_anthropic_tools_stream(
        [], [], "rules<!--CACHE_BOUNDARY-->notes", 0.5, 300, enable_thinking=True, thinking_budget=80)]
    assert events == [{"type": "tool_use_block", "id": "s", "name": "read", "input": {"n": 1}},
                      {"type": "stop", "stop_reason": "tool_use", "usage": {"output_tokens": 3}}]
    body = requests[0][1]
    assert body["system"] == [{"type": "text", "text": "rules", "cache_control": {"type": "ephemeral"}},
                              {"type": "text", "text": "notes"}]
    assert body["max_tokens"] == 380 and "temperature" not in body


def test_historical_price_estimates():
    assert _calc_cost_usd("claude-haiku-4", 1_000_000, 1_000_000) == 4.8
    assert _calc_cost_usd("unknown", 1_000_000, 0) == 3.0
    assert _calc_cost_usd("claude-opus-4", 0, 5) == 0.0
