"""聊天回复末尾「涉及文件」段落：命令类工具入参不算涉及文件。"""
import pytest

from services.chat.assistant_turn import _build_touched_files_block, _paths_from_tool_payload


@pytest.mark.parametrize("hint", [
    '(command: cd /tmp && grep -n "Voice" IMMO_Client.log)',
    "(cmd: ls Source/Game)",
    "(query: Frame/Hitching)",
    "(pattern: SpawnCharacter|FrameTime)",
])
def test_command_like_hint_is_not_a_file(hint):
    """命令 / 检索词里带 / 或文件名，但不是读写文件，不该进「涉及文件」。"""
    assert _paths_from_tool_payload("Bash", None, hint) == []


def test_file_touch_tool_hint_keeps_path():
    assert _paths_from_tool_payload("Read", None, "(command: odd)") == ["(command: odd)"]


def test_hint_with_path_key_still_extracted():
    assert _paths_from_tool_payload("mcp__x__write", None, "(path: Config/DefaultEngine.ini)") == [
        "Config/DefaultEngine.ini"
    ]


def test_shell_command_only_turn_has_no_files_block():
    paths = []
    for hint in ("(command: cd /tmp && echo hi)", "(command: grep -n x Saved/Logs/A.log)"):
        paths.extend(_paths_from_tool_payload("shell", None, hint))
    assert paths == []
    assert _build_touched_files_block(paths, "D:/repo") == ""


def test_mixed_turn_lists_only_real_files():
    paths = ["D:/repo/Source/Game/A.cpp", "(command: grep -n x A.cpp)"]
    paths.extend(_paths_from_tool_payload("Bash", None, "(command: ls Source/Game)"))
    paths.extend(_paths_from_tool_payload("Edit", None, "Source/Game/A.cpp"))
    block = _build_touched_files_block(paths, "D:/repo")
    # 同一文件去重后只剩一条，命令被过滤
    assert block == "\n\n---\n📁 **涉及文件（完整路径）**\n- `Source/Game/A.cpp`\n"
