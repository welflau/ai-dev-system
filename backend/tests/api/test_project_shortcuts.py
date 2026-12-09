"""项目卡片只调用本地只读扫描；聊天附件过滤私有文件。"""
from unittest.mock import AsyncMock

import pytest
import project_draft
from services.chat import project_shortcuts as shortcuts


@pytest.mark.asyncio
@pytest.mark.parametrize("existing", [True, False])
async def test_path_shortcut_and_action_agree_without_a_backend_server(tmp_path, monkeypatch, existing):
    lookup = AsyncMock(return_value={"id":"p","name":"工作室"} if existing else None)
    scan = AsyncMock(return_value={"project_name":"识别名","traits":["engine:ue5"],"suggested_mode":"manual",
                                   "root_vcs":"git","extra_paths":[{"path":"extra"}]})
    monkeypatch.setattr(project_draft.projects, "by_repo_path", lookup)
    monkeypatch.setattr(project_draft, "inspect_directory", scan)
    direct = await shortcuts._detect_and_handle_path(str(tmp_path), [])
    action = (await project_draft.prepare({"local_path":str(tmp_path)})).data
    if existing:
        assert direct == action == dict(type="switch_project", project_id="p", project_name="工作室", message="项目「工作室」已存在，正在切换…")
        scan.assert_not_called()
    else:
        assert direct["name"] == action["name"] == "识别名"
        assert direct["extra_paths"] == action["extra_paths"] == [{"path":"extra"}]
        assert direct["type"] == action["type"] == "confirm_project"
        assert scan.await_count == 2


@pytest.mark.asyncio
async def test_empty_name_cannot_match_open_project():
    assert await shortcuts._detect_open_project("打开错字项目", [{"id":"blank","name":""}]) is None


def test_file_references_limit_and_private_basename(tmp_path):
    allowed = tmp_path / "ok.txt"
    allowed.write_text("项目说明", encoding="utf8")
    private = tmp_path / "fixture.key"
    private.write_text("测试占位", encoding="utf8")
    large = tmp_path / "large.txt"
    large.write_bytes(b"x" * 100001)
    result, warnings = shortcuts._expand_file_refs(" ".join(f"@{p}" for p in [allowed, private, large]))
    assert "项目说明" in result and "测试占位" not in result and len(warnings) == 2
    assert shortcuts._private_reference(tmp_path / ".env.local")
    assert shortcuts._private_reference(tmp_path / "auth.json")
