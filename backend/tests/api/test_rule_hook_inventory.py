"""仅在临时项目和临时用户目录中列规则和钩子。钩子命令只用作展示字符串。"""
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from api import projects
import pack_installer
import plugin_scanner


@pytest.mark.asyncio
async def test_project_copies_override_pack_rules_and_hooks_keep_their_sources(tmp_path, monkeypatch):
    home, repo, other, packs, plugin = [tmp_path / n for n in ("home", "repo", "other", "packs", "plugin")]
    def write(path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf8")
    def hook(path, name):
        write(path,json.dumps({"hooks":{"Post":[{"matcher":"Save","hooks":[{"type":"command","command":name}]}]}}))
    hook(home / ".cursor/settings.json", "user sample")
    hook(repo / ".claude/settings.json", "project sample")
    hook(other / ".claude/settings.json", "other sample")
    hook(packs / "one/shared/hooks/file.json", "pack sample")
    hook(plugin / "hooks/hooks.json", "plugin sample")
    write(repo / ".cursor/rules/nested/widgets.mdc", "---\ntitle: Widgets\nglobs: *.js\n---\nBody")
    write(repo / ".claude/packs/one/rules.md", "local copy")
    write(packs / "one/shared/rules.md", "unused upstream")
    write(packs / "two/shared/rules.md", "upstream fallback")
    write(plugin / "rules/enabled.md", "included")
    write(plugin / "fragments/optional.md", "excluded")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(pack_installer, "_PACKS_DIR", packs)
    monkeypatch.setattr(plugin_scanner, "iter_active_plugins", lambda: [
        {"path":str(plugin),"cli":"codebuddy","name":"sample","marketplace":"local"}])
    monkeypatch.setattr(projects.project_repo, "workspace_paths", AsyncMock(side_effect=lambda db, pid:{
        "git_repo_path":str(repo if pid == "p" else other), "extra_paths": "[]"}))
    monkeypatch.setattr(projects.project_repo,"get_repo_path", AsyncMock(return_value=str(repo)))
    monkeypatch.setattr(projects.pack_records, "project_names", AsyncMock(return_value=["one","two"]))
    rules = await projects.get_project_rules_all("p")
    assert [(r["name"], r["preview"], r["globs"]) for r in rules["cursor"]] == [("Widgets","Body","*.js")]
    assert [r["content"] for r in rules["pack"]] == ["local copy","upstream fallback"]
    assert [r["content"] for r in rules["plugin"]] == ["included"]
    hooks = await projects.get_project_hooks_all("p")
    assert [h["command"] for h in hooks["all"]] == ["user sample","project sample","pack sample","plugin sample"]
    assert hooks["counts"]["total"] == 4 and hooks["plugin"][0]["plugin_root"] == str(plugin)
    assert hooks["pack"][0]["rel_path"] == "shared/hooks/file.json"
    assert hooks["project"][0]["name"] == "Post [Save]"
    assert (await projects.get_project_hooks_all("q"))["project"][0]["command"] == "other sample"
    write(repo / ".claude/settings.json", json.dumps({"hooks":{
        "Post":[{"hooks":[None, {"command":42}, {"command":"valid sibling"}]}]}}))
    assert [h["command"] for h in (await projects.get_project_hooks_all("p"))["project"]] == ["valid sibling"]
