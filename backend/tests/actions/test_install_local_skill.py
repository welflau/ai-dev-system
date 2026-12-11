"""InstallLocalSkillAction：把本地目录（含 SKILL.md）装成 Skill。不碰真实 use_skills/。"""
import pytest
import pytest_asyncio

from actions.chat.install_local_skill import InstallLocalSkillAction
from skill_install import install_local_skill_impl

SKILL_MD = """---
name: utrace-cli
description: 分析 Unreal Insights utrace 文件
---
# utrace-cli
用法见正文。
"""


@pytest_asyncio.fixture
async def env(tmp_path, monkeypatch):
    monkeypatch.setattr("skill_install._USE_SKILLS_DIR", tmp_path / "use_skills")
    monkeypatch.setattr("skill_install._CODEBUDDY_SKILLS_DIR", tmp_path / "codebuddy_skills")
    import skill_install
    reloaded = {"n": 0}
    monkeypatch.setattr(skill_install.runtime_facade, "skills_reload", lambda: reloaded.__setitem__("n", reloaded["n"] + 1))
    return tmp_path, reloaded


def make_skill(tmp_path, name="my-skill", frontmatter=SKILL_MD):
    src = tmp_path / "src" / name
    (src / "scripts").mkdir(parents=True)
    (src / "SKILL.md").write_text(frontmatter, encoding="utf-8")
    (src / "scripts" / "run.py").write_text("print('hi')\n", encoding="utf-8")
    return src


@pytest.mark.asyncio
async def test_install_system_default_name(env):
    tmp_path, reloaded = env
    src = make_skill(tmp_path, "utrace-cli")
    result = await install_local_skill_impl(str(src))
    assert result["ok"] and result["scope"] == "system" and result["dir_name"] == "utrace-cli"
    assert result["name"] == "utrace-cli" and "# utrace-cli" in result["skill_content"]
    dst = tmp_path / "use_skills" / "utrace-cli"
    assert (dst / "SKILL.md").is_file() and (dst / "scripts" / "run.py").is_file()
    assert reloaded["n"] == 1


@pytest.mark.asyncio
async def test_install_codebuddy_scope_and_custom_name(env):
    tmp_path, reloaded = env
    src = make_skill(tmp_path, "some-dir")
    result = await install_local_skill_impl(str(src), scope="codebuddy", name="renamed")
    assert result["ok"] and result["scope"] == "codebuddy" and result["dir_name"] == "renamed"
    assert (tmp_path / "codebuddy_skills" / "renamed" / "SKILL.md").is_file()
    assert reloaded["n"] == 0  # 非 system 不热重载


@pytest.mark.asyncio
async def test_invalid_scope_falls_back_to_system(env):
    tmp_path, _ = env
    src = make_skill(tmp_path)
    result = await install_local_skill_impl(str(src), scope="hacker")
    assert result["ok"] and result["scope"] == "system"


@pytest.mark.asyncio
async def test_missing_skill_md_and_missing_dir(env):
    tmp_path, _ = env
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "readme.txt").write_text("x")
    result = await install_local_skill_impl(str(plain))
    assert not result["ok"] and "没有 SKILL.md" in result["error"]
    assert not (await install_local_skill_impl(str(tmp_path / "nope")))["ok"]


@pytest.mark.asyncio
async def test_unsafe_name_rejected(env):
    tmp_path, _ = env
    src = make_skill(tmp_path)
    for bad in ("../x", "a/b", "a b", "a<b"):
        result = await install_local_skill_impl(str(src), name=bad)
        assert not result["ok"] and "非法名称" in result["error"], bad


@pytest.mark.asyncio
async def test_already_installed_and_overwrite(env):
    tmp_path, reloaded = env
    src = make_skill(tmp_path, "dup")
    await install_local_skill_impl(str(src))
    target = tmp_path / "use_skills" / "dup"
    marker = target / "MARKER"
    marker.write_text("old")
    # 不覆盖：保留旧内容
    result = await install_local_skill_impl(str(src))
    assert result["ok"] and result.get("already_installed") and marker.is_file()
    # 覆盖：重新复制
    result = await install_local_skill_impl(str(src), overwrite=True)
    assert result["ok"] and not result.get("already_installed") and not marker.exists()


@pytest.mark.asyncio
async def test_action_wraps_impl(env, tmp_path):
    src = make_skill(tmp_path, "via-action")
    result = await InstallLocalSkillAction().run({"source_path": str(src), "scope": "system"})
    assert result.success and result.data["type"] == "skill_installed" and result.data["dir_name"] == "via-action"
    assert (await InstallLocalSkillAction().run({"source_path": ""})).success is False


@pytest.mark.asyncio
async def test_mcp_tool_registered():
    import ads_data_mcp_server as mcp_server
    tool = next(t for t in mcp_server.mcp._tool_manager.list_tools() if t.name == "install_local_skill")
    assert set(tool.parameters["properties"]) == {"source_path", "scope", "name", "overwrite"}
