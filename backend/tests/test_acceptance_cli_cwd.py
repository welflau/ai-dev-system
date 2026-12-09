"""验收/审查类 CLI 调用必须用真实仓库 cwd（治验收幻觉根因）

背景（TK-20261110-48b6af）：acceptance_review 是纯文本评审调用，历史上被
丢进隔离空目录 ads_cli_pure_gen。codebuddy CLI 自带文件工具，一查工作目录
「0 个文件」就幻觉判定「产出文件全部缺失 / 全目录树 0 个文件」，判 1 分
打回 → rework 重写代码 → tsc 失败 → blocked → 无限循环。

修复：验收/审查类调用 cwd 指向项目真实仓库；prompt 同时声明「注入证据是
唯一事实，禁止用工作目录文件树判断交付物缺失」。
"""
from llm_client import cli_needs_repo_cwd
from actions.acceptance_review import AcceptanceReviewAction


def test_review_calls_get_repo_cwd():
    """验收/代码审查必须拿真实仓库 cwd，否则被丢进隔离空目录幻觉"""
    assert cli_needs_repo_cwd("ProductAgent", "acceptance_review", False) is True
    assert cli_needs_repo_cwd("ReviewAgent", "code_review", False) is True


def test_pure_generation_still_isolated():
    """纯生成类仍走隔离空目录，避免 CLI 自主跑 git/Bash 空转"""
    for agent, action in [
        ("DevAgent", "develop"),
        ("DevAgent", "fix_issues"),
        ("PlannerAgent", "write_prd"),
        ("ArchitectAgent", "design_architecture"),
    ]:
        assert cli_needs_repo_cwd(agent, action, False) is False, (agent, action)


def test_chat_and_skill_io_get_repo_cwd():
    """聊天 / SkillRunner 一直用仓库 cwd，行为不变"""
    assert cli_needs_repo_cwd("ChatAssistant", "chat", False) is True
    assert cli_needs_repo_cwd("DevAgent", "develop", True) is True


def test_preview_not_matched_as_review():
    """"preview" 含 "review" 子串，不能被误判为审查类"""
    assert cli_needs_repo_cwd("TestAgent", "preview_scan", False) is False
    assert cli_needs_repo_cwd("DeployAgent", "gen_preview", False) is False


import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest

from actions import acceptance_review as acceptance
from actions.schemas import ReviewOutput
import llm_client
from plugins import acceptance as plugin_acceptance


@pytest.mark.asyncio
@pytest.mark.parametrize("cli,degraded", [(True, False), (False, True)])
async def test_acceptance_uses_injected_evidence_and_only_extracts_on_pass(cli, degraded, monkeypatch):
    client = SimpleNamespace(api_format="cli" if cli else "anthropic")
    monkeypatch.setattr(llm_client, "get_effective_llm_client", AsyncMock(return_value=client))
    monkeypatch.setattr(plugin_acceptance, "build_plugin_acceptance_evidence", AsyncMock(return_value={
        "extra_check_items":["按钮可操作"], "evidence_markdown":"预置运行记录"}))
    fill = AsyncMock()
    node = SimpleNamespace(fill=fill, degraded=degraded, degrade_reason="离线模式超时" if degraded else "",
                           instruct_content=ReviewOutput(score=8, feedback="功能可用"))
    monkeypatch.setattr(acceptance, "ActionNode", lambda **opts: node)
    extract = AsyncMock()
    monkeypatch.setattr(acceptance, "_async_extract_skill", extract)
    action = AcceptanceReviewAction()
    monkeypatch.setattr(action, "_run_and_screenshot", AsyncMock(return_value={"url":"screenshots/fixture.png"}))
    image = "data:image/png;base64,ZmFrZQ=="
    monkeypatch.setattr(acceptance, "_load_screenshot_as_data_url", lambda *args: image)
    result = await action.run({"ticket_title":"验证按钮","project_id":"demo","dev_result":{"files":{"btn.js":"code"}}})
    prompt = fill.await_args.kwargs["req"]
    assert "事实来源" in prompt and "严禁列出" in prompt and "唯一依据" in prompt
    assert "按钮可操作" in prompt and "预置运行记录" in prompt and "btn.js" in prompt
    assert fill.await_args.kwargs["images"] == (None if cli else [image])
    assert result.data["status"] == ("acceptance_rejected" if degraded else "acceptance_passed")
    await asyncio.sleep(0)
    if degraded:
        assert "离线模式超时" in result.data["issues"][0]
        extract.assert_not_awaited()
    else:
        extract.assert_awaited_once()
    assert "按钮可操作" in result.files["docs/acceptance-review.md"]
