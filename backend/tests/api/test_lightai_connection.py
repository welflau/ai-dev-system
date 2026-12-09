from unittest.mock import AsyncMock

import httpx
import pytest

from services import lightai_connection as connection

pytestmark = pytest.mark.asyncio


def gateway(monkeypatch, handle):
    monkeypatch.setattr(connection.settings, "LIGHTAI_API_BASE", "https://provider.test")
    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    monkeypatch.setattr(connection.httpx, "AsyncClient", lambda **kwargs: client)


@pytest.mark.parametrize("busy_at_http_level", [True, False])
async def test_busy_with_readable_task_does_not_clear_pause(monkeypatch, busy_at_http_level):
    methods = []

    def handle(req):
        methods.append(req.method)
        if req.method == "POST":
            return httpx.Response(429 if busy_at_http_level else 200, json={"code": 429},
                                  headers={"Retry-After": "15"})
        assert req.url.path == "/api/lightai/get_task_status/completed-job"
        return httpx.Response(200, json={"data": {"status": 2}})

    gateway(monkeypatch, handle)
    store = AsyncMock()
    store.fetch_one.return_value = {"external_task_id": "completed-job"}
    result = await connection.check("test", store=store, project_id="project")
    assert result["status"] == "rate_limited" and result["task_readable"] is True
    assert methods == ["POST", "GET"] and "15 秒" in result["message"]
    assert store.fetch_one.await_args.args[1] == ("project",)


@pytest.mark.parametrize("read_reply", [{"message": "任务不存在"}, {"code": 401, "status": 2}])
async def test_unverified_task_cannot_mask_generation_limit(monkeypatch, read_reply):
    gateway(monkeypatch, lambda req: httpx.Response(429) if req.method == "POST"
            else httpx.Response(200, json=read_reply))
    store = AsyncMock()
    store.fetch_one.return_value = {"external_task_id": "old-job"}
    result = await connection.check("test", store=store)
    assert result["status"] == "rate_limited" and result["task_readable"] is None


@pytest.mark.parametrize(("http", "body", "expected"), [
    (401, {}, "auth_rejected"), (200, {"code": "401"}, "auth_rejected"),
    (403, {}, "forbidden"), (503, {}, "unverified"),
])
async def test_only_rejected_credentials_prompt_for_refresh(monkeypatch, http, body, expected):
    gateway(monkeypatch, lambda _: httpx.Response(http, json=body))
    store = AsyncMock()
    assert (await connection.check("test", store=store))["status"] == expected
    store.fetch_one.assert_not_awaited()


@pytest.mark.parametrize(("control_status", "expected"), [(401, "ok"), (429, "unverified")])
async def test_generation_auth_requires_conclusive_control(monkeypatch, control_status, expected):
    calls = iter((httpx.Response(400, json={"message": "unknown service"}), httpx.Response(control_status)))
    gateway(monkeypatch, lambda _: next(calls))
    assert (await connection.check("test"))["status"] == expected
