from unittest.mock import AsyncMock

import pytest
from actions.base import ActionResult
from actions.host_operations import server_action, catalog_descriptions
from actions.chat.set_session_flag import SetSessionFlagAction
from api import chat
from session_flags import get_session_flag


@pytest.mark.parametrize("name", ["create_project","pause_requirement","pause_requirements_batch","resume_requirement","competitor_analysis"])
def test_only_expected_host_action_is_constructed(name):
    assert server_action(name).name == name
    with pytest.raises(ValueError):
        server_action("not_registered")
    assert {row["name"] for row in catalog_descriptions()} >= {"write_code","code_review"}


@pytest.mark.asyncio
async def test_mcp_batch_keeps_filter_and_reason(monkeypatch):
    action = server_action("pause_requirements_batch")
    result = ActionResult(success=True,data={"count":2})
    stub = AsyncMock(return_value=result)
    monkeypatch.setattr(type(action),"run",stub)
    response = await chat._mcp_requirement_control("p","pause_requirements_batch",{"filter":"submitted","reason":"整理"})
    assert response == {"status":"ok","result":result.to_dict()}
    stub.assert_awaited_once_with({"project_id":"p","requirement_ids":[],"filter":"submitted","reason":"整理"})


@pytest.mark.asyncio
async def test_command_and_action_share_session_flags_and_invalid_input_is_reported(monkeypatch):
    from session_flags import _SESSION_FLAGS
    monkeypatch.setitem(_SESSION_FLAGS,"fixture",{})
    handler = SetSessionFlagAction()
    assert not (await handler.run({"session_id":"fixture","flag":"max_turns","value":"不是数字"})).success
    assert (await handler.run({"session_id":"fixture","flag":"max_turns","value":"33"})).success
    assert get_session_flag("fixture","max_turns") == 33
