"""用注册的 Agent 和替代的模型动作检测功能探针；不调用模型、Git 或编辑器。"""
from unittest.mock import AsyncMock

import pytest

from agents.product import ProductAgent
from agents.test import TestAgent as TicketTestAgent
from api import agent_test


@pytest.mark.asyncio
async def test_product_probe_reaches_decomposition(monkeypatch):
    action = AsyncMock(return_value={"status": "success", "tickets": [{"title": "例子"}]})
    monkeypatch.setattr(ProductAgent, "run_action", action)
    monkeypatch.setattr(agent_test, "registered_agents", lambda: {"ProductAgent": ProductAgent})
    result = await agent_test._test_product_agent("studio")
    assert result["status"] == "success"
    name, context = action.await_args.args
    assert name == "decompose" and context["project_id"] == "studio"


@pytest.mark.asyncio
async def test_test_agent_probe_reviews_fixture_without_running_project(monkeypatch):
    action = AsyncMock(return_value={"status": "success", "score": 8})
    monkeypatch.setattr(TicketTestAgent, "run_action", action)
    monkeypatch.setattr(TicketTestAgent, "_run_registered_action", AsyncMock(side_effect=AssertionError("不运行外部插件")))
    monkeypatch.setattr(agent_test, "registered_agents", lambda: {"TestAgent": TicketTestAgent})
    result = await agent_test._test_test_agent("studio")
    assert result == {"status": "success", "score": 8}
    name, context = action.await_args.args
    assert name == "code_review" and "hello.py" in context["dev_result"]["files"]


@pytest.mark.asyncio
async def test_missing_registered_agent_is_reported_as_failed_probe(monkeypatch):
    monkeypatch.setattr(agent_test, "registered_agents", lambda: {})
    ok, err, _ = await agent_test._run_with_timeout(agent_test._test_dev_agent("studio"))
    assert not ok and "DevAgent" in err["error"]
