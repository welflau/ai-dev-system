"""旧文本动作只走固定协议。用替身记录调用，不写仓库、不请求外部服务。"""
import importlib
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from api.chat import _clean_action_tags, _parse_and_execute_action

pytestmark = pytest.mark.asyncio


def watch(monkeypatch, module, cls, success=True):
    handler = getattr(importlib.import_module("actions.chat." + module), cls)
    run = AsyncMock(return_value=SimpleNamespace(success=success, data={"observed": cls}, error="sample"))
    monkeypatch.setattr(handler, "run", run)
    return run


@pytest.mark.parametrize("tag,module,cls", [
    ("CONFIRM_REQUIREMENT", "confirm_requirement", "ConfirmRequirementAction"),
    ("CONFIRM_DIRECT_TICKET", "confirm_requirement", "ConfirmDirectTicketAction"),
    ("CONFIRM_BUG", "confirm_bug", "ConfirmBugAction"),
    ("GENERATE_IMAGE", "generate_image", "GenerateImageAction"),
    ("CREATE_REQUIREMENT", "create_requirement", "CreateRequirementAction"),
    ("PAUSE_REQUIREMENT", "pause_requirement", "PauseRequirementAction"),
    ("RESUME_REQUIREMENT", "resume_requirement", "ResumeRequirementAction"),
    ("CLOSE_REQUIREMENT", "close_requirement", "CloseRequirementAction"),
    ("GENERATE_DOCUMENT", "generate_document", "GenerateDocumentAction"),
    ("GIT_LOG", "git_log", "GitLogAction"),
    ("GIT_LIST_BRANCHES", "git_list_branches", "GitListBranchesAction"),
    ("GIT_SWITCH_BRANCH", "git_switch_branch", "GitSwitchBranchAction"),
    ("GIT_READ_FILE", "git_read_file", "GitReadFileAction"),
    ("GIT_MERGE", "git_merge", "GitMergeAction"),
])
async def test_supported_tags_keep_nested_json_and_response(monkeypatch, tag, module, cls):
    run = watch(monkeypatch, module, cls)
    block = '[ACTION:' + tag + '] {"opts":{"a":[1]}} [/ACTION]'
    assert await _parse_and_execute_action("p", {}, block) == {"observed": cls}
    run.assert_awaited_once_with({"opts": {"a": [1]}, "project_id": "p"})


async def test_document_precedence_headers_and_legacy_result(monkeypatch):
    run = watch(monkeypatch, "generate_document", "GenerateDocumentAction", success=False)
    reply = 'text [ACTION:GIT_LOG] {} [/ACTION] [ACTION:GENERATE_DOCUMENT]\nFILENAME: a.md\nTitle: A\n---\n A---B [/ACTION]'
    assert await _parse_and_execute_action("p", {}, reply) == {"observed": "GenerateDocumentAction"}
    run.assert_awaited_once_with({"project_id": "p", "filename": "a.md", "title": "A", "content": "A---B"})
    assert _clean_action_tags(reply + " [ACTION:CONFIRM_BUG] truncated") == "text"


async def test_first_general_block_only_and_bad_json_fallback(monkeypatch):
    run = watch(monkeypatch, "confirm_bug", "ConfirmBugAction", success=False)
    block = '[ACTION:CONFIRM_BUG] {"title":"sample",} [/ACTION]'
    assert await _parse_and_execute_action("p", {}, '[ACTION:OTHER] {} [/ACTION]' + block) is None
    assert await _parse_and_execute_action("p", {}, '[ACTION:GENERATE_DOCUMENT] broken [/ACTION]' + block) is None
    run.assert_not_awaited()
    assert await _parse_and_execute_action("p", {}, block + block) is None
    run.assert_awaited_once_with({"project_id": "p", "title": "sample"})


@pytest.mark.parametrize("tag,module,cls", [
    ("CONFIRM_BUG", "confirm_bug", "ConfirmBugAction"),
    ("GENERATE_DOCUMENT", "generate_document", "GenerateDocumentAction"),
])
async def test_action_uses_project_selected_by_route(monkeypatch, tag, module, cls):
    run = watch(monkeypatch, module, cls)
    await _parse_and_execute_action("active", {}, '[ACTION:' + tag + '] {"project_id":"old"} [/ACTION]')
    run.assert_awaited_once_with({"project_id": "active"})


async def test_non_object_document_has_no_action(monkeypatch):
    run = watch(monkeypatch, "generate_document", "GenerateDocumentAction")
    assert await _parse_and_execute_action("p", {}, '[ACTION:GENERATE_DOCUMENT] ["x"] [/ACTION]') is None
    run.assert_not_awaited()
