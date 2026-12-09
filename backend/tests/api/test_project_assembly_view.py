"""只用固定目录预览项目设置，不装插件、不连接 MCP、不执行成员。"""
from types import SimpleNamespace

import pytest

from api import projects
import skills
from orchestrator import orchestrator
from sop import loader as sop_loader
from mcp_client import mcp_client


@pytest.mark.asyncio
async def test_preview_skips_missing_catalog_entries_without_hiding_valid_ones(monkeypatch):
    class Excluded:
        available_for_traits = {"none_of": ["category:video"]}
    monkeypatch.setattr(orchestrator, "agents", {"Editor": object(), "Builder": Excluded()})
    monkeypatch.setattr(sop_loader, "compose_sop", lambda **k: {
        "stages": [{"id": "draft", "agent": "Editor"}], "composed_from_fragments": ["video"]})
    monkeypatch.setattr(skills, "skill_loader", SimpleNamespace(
        skills={"known": {"name": "分镜"}}, rules={"one": {"alwaysApply": True}},
        get_skills_for_agent=lambda *a, **k: ["stale", "known"], get_rules_for_context=lambda **k: ["gone", "one"]))
    monkeypatch.setattr(mcp_client, "get_status", lambda: {"servers": {
        "video": {"enabled_for_traits": {"all_of": ["category:video"]}, "tools": [{"name": "preview"}]}}})
    res = await projects.preview_assembly(projects.PreviewAssemblyRequest(traits=["category:video"]))
    config = res["effective_config"]
    assert config["agents"]["active"] == ["Editor"] and config["agents"]["excluded"][0]["agent"] == "Builder"
    assert [row["id"] for row in config["skills_by_agent"]["Editor"]] == ["known"]
    assert [row["id"] for row in config["rules"]] == ["one"]
    assert config["mcps"][0]["applicable_to_traits"] and config["mcps"][0]["tools_count"] == 1
    assert config["sop"]["fragments_activated"] == ["video"]
    assert res["suggestions"][0]["trait"] == "pipeline:video"
