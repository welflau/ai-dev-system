"""盘点临时项目的文本定义，无真实插件和模型。"""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from api import commands, projects
import orchestrator
import pack_installer
import plugin_scanner


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf8")


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    repo, packs, plugin = (tmp_path / n for n in ("repo", "packs", "plugin"))
    monkeypatch.setattr(projects.project_repo, "get_repo_path", AsyncMock(return_value=str(repo)))
    monkeypatch.setattr(projects.project_repo, "get_project", AsyncMock(return_value={"git_repo_path": str(repo)}))
    monkeypatch.setattr(projects.pack_records, "project_names", AsyncMock(return_value=["example"]))
    monkeypatch.setattr(pack_installer, "_PACKS_DIR", packs)
    monkeypatch.setattr(plugin_scanner, "iter_active_plugins", lambda: [
        {"path": plugin, "name": "sample", "cli": "codebuddy", "marketplace": "test"}])
    return repo, packs, plugin


@pytest.mark.asyncio
async def test_command_display_uses_the_winning_definition(workspace):
    repo, packs, plugin = workspace
    for cli in ("claude", "cursor"):
        write(repo / f".{cli}/commands/check.md", f"---\ndescription: {cli} description\n---\n{cli} body")
    write(repo / ".ads/commands/opsx/photo.md", "OpenSpec example")
    write(repo / ".claude/packs/example/commands/tool/a.md", "Pack example")
    write(plugin / "commands/tool/b.md", "Plugin example")
    menu = commands.get_all_commands(str(repo))
    assert menu["check"]["source"] == "cursor"
    view = await projects.get_project_commands_all("p")
    selected, = [c for c in view["project"] if c["name"] == "check"]
    assert selected["description"] == "cursor description" and selected["cli"] == "cursor"
    assert selected["content"].endswith("cursor body") and Path(selected["file"]).parent.parent.name == ".cursor"
    assert view["openspec"][0]["name"] == "opsx/photo"
    assert view["pack"][0]["name"] == "tool/a" and view["plugin"][0]["name"] == "tool/b"
    assert view["counts"]["total"] == len(view["all"])


@pytest.mark.asyncio
async def test_one_invalid_builtin_does_not_hide_later_agents(workspace, monkeypatch):
    repo, packs, plugin = workspace
    agent = SimpleNamespace(react_mode=SimpleNamespace(value="single"), list_actions=lambda: ["example"])
    monkeypatch.setattr(orchestrator.orchestrator, "agents", {"broken": object(), "shared": agent})
    for name, path in (("shared", repo / ".claude/agents/local.md"), ("shared", plugin / "agents/shared.md"),
                       ("pack item", repo / ".codebuddy/agents/pack-agent.md")):
        write(path, f"---\nname: {name}\n---\nexample body")
    write(packs / "example/shared/agents/pack-agent.md", "original definition")
    view = await projects.get_project_agents_all("p")
    builtin, = [row for row in view["builtin"] if row["name"] == "shared"]
    assert not builtin["is_active"] and builtin["override_by"] == "user"
    assert view["user"][0]["preview"] == "example body" and view["user"][0]["is_active"]
    assert view["pack"][0]["pack_name"] == "example" and view["plugin"][0]["override_by"] == "user"
