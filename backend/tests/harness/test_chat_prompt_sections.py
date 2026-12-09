"""提示编排使用离线目录和临时会话，不启用模型或读取用户配置。"""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from agents import chat_prompts as p
from llm.cli import settings_args


@pytest.mark.asyncio
async def test_project_template_preserves_directives_paths_and_raw_context(tmp_path, monkeypatch):
    root = tmp_path / "skills"
    (root / "explicit").mkdir(parents=True)
    (root / "explicit/SKILL.md").write_text("fixture", encoding="utf8")
    project = {"id":"p", "name":"{name}$project_name", "mode":"manual", "git_repo_path":"D:/UE App",
               "traits":"engine:ue5,category:game", "extra_paths":'[null, "invalid", {"path":"D:/B","vcs":"p4","writable":false}]'}
    monkeypatch.setattr(p, "skill_loader", SimpleNamespace(
        get_rules_for_context=lambda **kwargs: ["coding"] if kwargs["scene"] == "coding" else [],
        rules={"coding":{"content":"规则内容"}}, load_project_rules=lambda _: "目录规则",
        build_index_for_agent=lambda *a, **k:"工具清单"))
    monkeypatch.setattr(p, "get_enabled_packs", AsyncMock(return_value={"base"}))
    monkeypatch.setattr(p.projects, "get_repo_path", AsyncMock(return_value="fixture"))
    monkeypatch.setattr(p, "db", SimpleNamespace(fetch_all=AsyncMock(return_value=[])))
    monkeypatch.setattr(p.pending_skills_manager, "count_pending", AsyncMock(return_value=0))
    monkeypatch.setattr(p.project_skill_sources, "_enum_project_skill_dirs", AsyncMock(return_value=[root]))
    monkeypatch.setattr(p.project_skill_sources, "_agent_skill_meta",
                        AsyncMock(return_value={"name":"样本", "manual_only":True, "description":"仅显式"}))
    agent = SimpleNamespace(agent_type="ChatAssistant", get_memory_prompt=AsyncMock(return_value="记忆样本"))
    text = await p.project_prompt(agent, project, {"user_message":"修复 bug", "recent_requirements":[None,{}],
                                  "knowledge_content":"原始 $project_name {unknown}"}, history_len=2)
    for marker in ("规则内容", "目录规则", "D:/B", "**[只读]**", "智能任务识别", "仅用户显式点名时才可加载",
                   "agent.explicit", "D:/UE App", "deploy_ucp.py", "{name}$project_name", "记忆样本"):
        assert marker in text
    assert text.index("规则内容") < text.index("目录规则") < text.index("<!--CACHE_BOUNDARY-->") < text.index("原始 $project_name {unknown}")


@pytest.mark.asyncio
async def test_ue_chat_finds_game_content_under_engine_repository(tmp_path):
    (tmp_path / "Engine").mkdir()
    game = tmp_path / "Client $One"
    (game / "Content").mkdir(parents=True)
    (game / "Client.uproject").touch()
    (game / "Content/ABP_PlayerMain_Template.uasset").touch()
    (tmp_path / ".gitignore").write_text("/Client $One/\n", encoding="utf-8")

    section = await p._ue_section({"git_repo_path": str(tmp_path)}, [], "读取主角的ABP")

    assert "`Client $One/Client.uproject`" in section
    assert "`Client $One/Content`" in section
    assert "`Client $One/Content/ABP_PlayerMain_Template.uasset`" in section
    assert "`Glob.path`" in section and "`mcp__ads_project_files__find_project_files`" in section
    assert f'--project-path "{tmp_path.as_posix()}"' in section


@pytest.mark.asyncio
async def test_ue_chat_prefers_a_root_project_and_shows_ambiguity_without_one(tmp_path):
    for name in ("Client", "Demo"):
        directory = tmp_path / name
        directory.mkdir()
        (directory / f"{name}.uproject").touch()
    root_project = tmp_path / "Root.uproject"
    root_project.touch()
    project = {"git_repo_path": str(tmp_path)}

    section = await p._ue_section(project, [])
    assert "`Root.uproject`" in section
    assert "Client/Client.uproject" not in section and "Demo/Demo.uproject" not in section
    assert "游戏资产目录：" not in section

    root_project.unlink()
    section = await p._ue_section(project, [])
    assert "`Client/Client.uproject`" in section and "`Demo/Demo.uproject`" in section
    assert "无法判断时请用户指定" in section


def test_codebuddy_mounts_the_read_only_finder_for_ue_project_chat(tmp_path, monkeypatch):
    game = tmp_path / "Client"
    game.mkdir()
    (game / "Client.uproject").touch()
    monkeypatch.setattr(settings_args, "_add_project_servers", lambda *args: None)
    context = SimpleNamespace(action="chat_stream", agent_type="ChatAssistant", skill_io=None,
                              project_id="project", session_id="session")

    def servers(cwd):
        flags, temp = settings_args.build_settings_args("codebuddy", str(cwd), context)
        assert flags[:2] == ["--mcp-config", temp]
        try:
            return json.loads(Path(temp).read_text(encoding="utf-8"))["mcpServers"], flags[2:]
        finally:
            Path(temp).unlink()

    ue_servers, ue_flags = servers(tmp_path)
    assert ue_servers["ads_project_files"]["args"][-1] == str(tmp_path)
    assert ue_flags[:3] == ["--disallowedTools", "Glob", "--append-system-prompt"]
    non_ue = tmp_path / "non-ue"
    non_ue.mkdir()
    non_ue_servers, non_ue_flags = servers(non_ue)
    assert "ads_project_files" not in non_ue_servers and non_ue_flags == []


def test_global_template_has_no_project_rules_or_project_memory(monkeypatch):
    def rules(**scope):
        assert scope == {"traits":[], "enabled_packs":set(), "scene":None}
        return ["base"]
    monkeypatch.setattr(p, "skill_loader", SimpleNamespace(get_rules_for_context=rules, rules={"base":{"content":"只读规则"}},
                                                          build_index_for_agent=lambda *a, **k:"全局技能"))
    text = p.global_prompt(SimpleNamespace(agent_type="ChatAssistant"),
                           [{"name":"项目 $preset_section", "id":"p"}],
                           [SimpleNamespace(preset_id="fixture", label="推荐方案",score=7,traits=["platform:web"])])
    assert all(x in text for x in ("只读规则", "全局技能", "项目 $preset_section", "推荐方案", "fixture"))


def test_cancelled_web_requirement_cannot_steer_a_video_project():
    summary = p._requirement_summary({"recent_requirements":[{"id":"old", "status":"cancelled", "title":"网页 MVP"}]}, True)
    assert "误拆已取消" in summary and "第一集试片" in summary
