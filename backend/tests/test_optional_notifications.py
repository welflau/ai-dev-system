"""An unavailable SSE transport must not undo cancellation; cancellation of the caller still propagates."""
import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from api import tickets


@pytest.mark.asyncio
async def test_cancel_survives_notification_failure(monkeypatch, caplog):
    row = {"id": "ticket", "project_id": "project", "status": "testing"}
    begin, abort, announce = AsyncMock(return_value={"action": "cancel"}), AsyncMock(), AsyncMock()
    monkeypatch.setattr(tickets.operator_transitions, "begin_cancel", begin)
    monkeypatch.setattr(tickets, "_abort_ticket_runtime", abort)
    monkeypatch.setattr(tickets.operator_transitions, "announce_operation", announce)
    publish = AsyncMock(side_effect=RuntimeError("payload must not be logged"))
    monkeypatch.setattr(tickets, "event_manager", Mock(publish_to_project=publish))

    assert await tickets._cancel_ticket_status_only(row) is True
    abort.assert_awaited_once_with("ticket")
    announce.assert_awaited_once()
    assert publish.await_args.args[:2] == ("project", "ticket_status_changed")
    assert "ticket_status_changed: cancelled (RuntimeError)" in caplog.text
    assert "payload must not be logged" not in caplog.text


@pytest.mark.asyncio
async def test_cancelled_caller_is_not_swallowed(monkeypatch):
    publish = AsyncMock(side_effect=asyncio.CancelledError)
    monkeypatch.setattr(tickets, "event_manager", Mock(publish_to_project=publish))
    with pytest.raises(asyncio.CancelledError):
        await tickets._publish_ticket_cancelled("project", "ticket", "testing")
