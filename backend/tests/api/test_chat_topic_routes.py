"""从 PM 流的 topic_route 事件验证话题切换；替换模型与持久化，保留真实切换逻辑。"""
import json
import sys
from contextlib import aclosing
from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from api import chat

pytestmark = pytest.mark.asyncio
SECTIONS = ("facts", "proposals", "open_questions", "decisions", "artifacts", "summary")


def board_with_topics(*titles):
    board = chat._empty_board("review", "studio", "当前")
    board.update(version=4, goal={"goal": "当前目标"},
                 topic_nodes=[{"title": title, "goal": {"goal": title}, "summary": [{"content": title}]}
                              for title in titles])
    return board


@pytest.fixture
def route_turn(monkeypatch):
    monkeypatch.setitem(sys.modules, "llm_client", SimpleNamespace(
        llm_client=None, set_llm_context=None, clear_llm_context=None))
    monkeypatch.setattr(chat, "_save_chat_message", AsyncMock())

    async def run(board, route, *, force=False, message="继续讨论"):
        saves = []

        async def save(value):
            value["version"] += 1
            saves.append(deepcopy(value))

        monkeypatch.setattr(chat, "_load_blackboard", AsyncMock(return_value=board))
        monkeypatch.setattr(chat, "_pm_route_topic", AsyncMock(return_value=route))
        monkeypatch.setattr(chat, "_save_blackboard", save)
        req = chat.GroupBoardRequest(message=message, force_new_topic=force, agents=["DevAgent"])
        events = {}
        async with aclosing(chat._group_board_pm_generator("studio", {}, req)) as stream:
            async for raw in stream:
                event, data = raw.decode().strip().split("\ndata: ", 1)
                name = event.removeprefix("event: ")
                events[name] = json.loads(data)
                if name == "topic_route":
                    break
        result = events["topic_route"]
        expected = ["turn_begin", "board_init", "pm_thinking"]
        if result["relation"] == "new":
            expected.append("pm_goal")
            assert events["pm_goal"]["goal"] == result["board"]["goal"]
        assert list(events) == expected + ["topic_route"]
        assert saves == ([] if result["relation"] == "continue" else [result["board"]])
        return result

    return run


async def test_continue_keeps_board(route_turn):
    board = board_with_topics("早先")
    original = deepcopy(board)
    assert await route_turn(board, None) == {"relation": "continue", "title": "当前", "board": original}


async def test_first_message_creates_goal_without_archiving_empty_title(route_turn):
    board = chat._empty_board("review", "studio", "只有标题")
    message = "分镜" * 45
    result = await route_turn(board, {"topic_relation": "continue"}, message=message)
    assert (result["relation"], result["title"]) == ("new", message[:80])
    assert board["topic_nodes"] == [] and board["version"] == 1
    assert board["goal"] == {"goal": message[:80], "acceptance_criteria": [], "participants": ["DevAgent"]}


async def test_new_topic_archives_all_sections_and_trims_oldest(route_turn):
    titles = [f"分支{i}" for i in range(8)]
    board = board_with_topics(*titles)
    content = {s: [{"content": s}] for s in SECTIONS}
    board.update(deepcopy(content))
    goal = {"goal": "新目标", "participants": ["TestAgent"], "acceptance_criteria": ["完成"]}
    result = await route_turn(board, {"topic_relation": "new", "topic_title": "新分镜", **goal})
    assert (result["relation"], result["title"], board["goal"]) == ("new", "新分镜", goal)
    assert [n["title"] for n in board["topic_nodes"]] == titles[1:] + ["当前"]
    archived = board["topic_nodes"][-1]
    assert datetime.fromisoformat(archived["archived_at"])
    assert archived["goal"] == {"goal": "当前目标"}
    assert all(archived[s] == content[s] and board[s] == [] for s in SECTIONS)


@pytest.mark.parametrize("force,missing_goal", [(True, False), (False, True)])
async def test_user_or_first_goal_overrides_resume(route_turn, force, missing_goal):
    board = board_with_topics("早先")
    if missing_goal:
        board["goal"] = None
        board["summary"] = [{"content": "仍有纪要"}]
    result = await route_turn(board, {"topic_relation": "resume", "topic_title": "早先"}, force=force)
    assert result["relation"] == "new" and [n["title"] for n in board["topic_nodes"]] == ["早先", "当前"]
    assert board["summary"] == []


@pytest.mark.parametrize("index", [0, 3, 7])
async def test_resume_at_capacity_preserves_every_other_branch(route_turn, index):
    titles = [f"分支{i}" for i in range(8)]
    board = board_with_topics(*titles)
    node = board["topic_nodes"][index]
    for s in SECTIONS:
        node[s] = [{"content": s}]
    result = await route_turn(board, {"topic_relation": "resume", "topic_title": titles[index]})
    assert (result["relation"], result["title"], board["goal"]) == ("resume", titles[index], node["goal"])
    assert [n["title"] for n in board["topic_nodes"]] == titles[:index] + titles[index+1:] + ["当前"]
    assert all(board[s] == node[s] and board[s] is not node[s] for s in SECTIONS)
    assert (board["session_id"], board["project_id"], board["version"]) == ("review", "studio", 5)


@pytest.mark.parametrize("titles,query,match", [
    (["AB-CD", "abcd"], "abcd", "abcd"),              # 精确优先，即使前面的标准化结果相同
    (["ABCDE", "ABC-D"], "abc", "ABC-D"),              # 选最高分
    (["ABCDE"], "abc", "ABCDE"),                      # 2 / 4 = 0.5
    (["ABCDEF"], "abc", None),                        # 2 / 5 < 0.5
    (["镜头A版"], "镜头-a 版!", "镜头A版"),
    (["ABC!", "abc?"], "a-b-c", "ABC!"),              # 并列取最早
    (["镜头", "镜"], "镜", "镜"),                       # 一个字也可精确匹配
    (["镜头"], "镜", None), (["镜头"], "", None),
])
async def test_resume_title_matching(route_turn, titles, query, match):
    board = board_with_topics(*titles)
    result = await route_turn(board, {"topic_relation": "resume", "topic_title": query})
    if match is None:
        assert (result["relation"], result["title"]) == ("new", query or "继续讨论")
        assert board["summary"] == []
    else:
        assert (result["relation"], result["title"]) == ("resume", match)
        assert board["summary"] == [{"content": match}] and board["decisions"] == []
