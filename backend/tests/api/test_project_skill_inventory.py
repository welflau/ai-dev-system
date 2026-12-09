"""在模拟项目、套件库、插件和用户目录中查询技能。"""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from api import projects
import pack_installer
import plugin_scanner
import skills


@pytest.mark.asyncio
async def test_skill_inventory_sources_limits_and_cli_views(tmp_path, monkeypatch):
    repo, extras, home, packs, plug = [tmp_path / n for n in ("repo", "extra", "home", "packs", "plugin")]
    def write(root, name, body):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf8")
    write(repo, ".claude/skills/widget/SKILL.md", "---\nname: Widget\n---\n" + "X" * 4100 + " TodoWrite")
    write(extras, ".workbuddy/skills/openspec-test/SKILL.md", "steps")
    write(repo, ".cursor/packs/copied/skills/copy.md", "copy")
    write(home, ".cursor/skills-cursor/home.md", "home")
    write(home, ".codebuddy/skills/legacy/SKILL.md", "old pack")
    write(packs, "old/shared/skills/legacy/SKILL.md", "original")
    write(plug, "SKILL.md", "plugin")
    write(plug, "README.md", "not a skill")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(pack_installer, "_PACKS_DIR", packs)
    monkeypatch.setattr(plugin_scanner, "iter_active_plugins", lambda: [
        {"path": str(plug), "cli":"claude", "name":"fixture", "marketplace":"local"}])
    monkeypatch.setattr(skills, "skill_loader", SimpleNamespace(skills={"b":{}}, get_skill_prompt=lambda sid:"prompt",
        get_all_skills_status=lambda:{"b":{"name":"builtin","description":"description","enabled":True,"priority":10}}))
    monkeypatch.setattr(projects.project_repo, "workspace_paths", AsyncMock(return_value={
        "git_repo_path":str(repo), "extra_paths":json.dumps([{"path":str(repo)}, {"path":str(extras)}])}))
    monkeypatch.setattr(projects.pack_records, "project_names", AsyncMock(return_value=["old"]))
    result = await projects.get_project_skills_all("p")
    assert result["counts"] == dict(builtin=1, project=1, user=1, pack=2, openspec=1, plugin=1,
                                    cursor=2, claude=2, codebuddy=1, workbuddy=1, total=7)
    widget, = result["project"]
    assert widget["name"] == "Widget" and widget["rel_path"] == ".claude/skills/widget/SKILL.md"
    assert len(widget["content"]) == 4000 and len(widget["preview"]) == 150 and widget["compat"] == "degraded"
    assert [(s["name"], s["pack_name"]) for s in result["pack"]] == [("Copy","copied"), ("Legacy","old")]
    assert [s["source"] for s in result["all"]] == ["builtin","project","user","pack","pack","openspec","plugin"]
    assert result["plugin"][0]["plugin_name"] == "fixture" and result["builtin"][0]["content"] == "prompt"
