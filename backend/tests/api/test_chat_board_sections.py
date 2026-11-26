"""群聊的模型写入、快照提示文本和两种生成器的 board_update 契约。"""
import json
import sys
from contextlib import aclosing
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from api import chat


def op(content, section="proposals", action="add"):
    return {"section": section, "op": action, "content": content}


def test_add_normalizes_own_prefix_and_keeps_other_authors():
    board = {"proposals": [{"agent": "PM", "content": "保留远景"}]}
    changed = chat._apply_board_writes(board, "Dev", [
        {"section": " proposals ", "content": " [Dev]： 保留远景 "}, op("[PM] 保留对白", action=" ADD "),
        op("[Dev]：， "), op("无效分区", "summary"),
    ])
    assert changed == {"proposals"}
    assert [(i["agent"], i["content"]) for i in board["proposals"]] == [
        ("PM", "保留远景"), ("Dev", "保留远景"), ("Dev", "[PM] 保留对白")]
    assert datetime.fromisoformat(board["proposals"][1]["ts"])


def test_remove_by_exact_text_across_authors_preserves_other_entries():
    board = {"facts": [{"agent": a, "content": c} for a, c in
                       [("PM", "三格"), ("Dev", "三格"), ("Dev", "三格备选")]]}
    assert chat._apply_board_writes(board, "Test", [op("三格", "facts", " REMOVE ")]) == {"facts"}
    assert board["facts"] == [{"agent": "Dev", "content": "三格备选"}]


def test_duplicate_and_missing_remove_are_not_changes():
    board = {"proposals": [{"agent": "Dev", "content": "远景", "ts": "old"}]}
    assert chat._apply_board_writes(board, "Dev", [op("远景"), op("片尾", "facts", "remove")]) == set()
    assert board == {"proposals": [{"agent": "Dev", "content": "远景", "ts": "old"}]}


@pytest.mark.parametrize("invalid", [op("误加", action="replace"), op("误加", action=3),
                                     op({"nested": "非文本"}), op("误加", section=["facts"])])
def test_bad_item_does_not_discard_following_valid_write(invalid):
    board = {}
    changed = chat._apply_board_writes(board, "Dev", [invalid, op("可用", "decisions")])
    assert changed == {"decisions"} and list(board) == ["decisions"]
    assert board["decisions"][0]["content"] == "可用"


@pytest.mark.parametrize("writes", [None, {"section": "facts"}, [None, 1, {}, op("  ")]])
def test_invalid_batch_or_empty_items_leave_board_alone(writes):
    board = {}
    assert not chat._apply_board_writes(board, "Dev", writes) and not board


def test_snapshot_order_and_hidden_fields():
    board = {"topic": "分镜", "summary": ["仅纪要"], "version": 9, "topic_nodes": [{"title": "旧稿"}],
             "artifacts": [{"content": "图稿"}], "decisions": [{"agent": "PM", "content": "同意"}],
             "facts": [{"agent": "Dev", "content": "两页"}, {"agent": "Test", "content": "已看"}], "proposals": []}
    assert chat._board_snapshot_text(board) == ("主题：分镜\nfacts:\n  - [Dev] 两页\n  - [Test] 已看"
                                                "\ndecisions:\n  - [PM] 同意\nartifacts:\n  - [?] 图稿")
    assert chat._board_snapshot_text({}) == "主题："


def test_malformed_stored_section_is_preserved_and_not_rendered():
    board = {"topic": "分镜", "facts": "旧格式", "proposals": [None]}
    assert chat._apply_board_writes(board, "Dev", [op("不要覆盖", "facts"), op("新共识", "decisions")]) == {"decisions"}
    assert board["facts"] == "旧格式"
    assert chat._board_snapshot_text(board) == "主题：分镜\ndecisions:\n  - [Dev] 新共识"


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["pm", "legacy"])
async def test_round_reports_only_effective_sections(monkeypatch, mode):
    board = chat._empty_board("review", "studio", "片头")
    board.update(goal={"goal": "定稿"}, proposals=[{"agent": "DevAgent", "content": "远景"}])
    client = SimpleNamespace(chat_json=AsyncMock(return_value={
        "public_message": "确认采用远景", "blackboard_writes": [op("远景"), op("未记录", "facts", "remove"),
                                                           op("采用远景", "decisions")]}))
    monkeypatch.setitem(sys.modules, "llm_client", SimpleNamespace(
        llm_client=client, get_effective_llm_client=AsyncMock(return_value=client),
        set_llm_context=lambda **kw: None, clear_llm_context=lambda: None))
    monkeypatch.setattr(chat, "_load_blackboard", AsyncMock(return_value=board))
    monkeypatch.setattr(chat, "_save_chat_message", AsyncMock())
    save = AsyncMock()
    monkeypatch.setattr(chat, "_save_blackboard", save)
    monkeypatch.setattr(chat, "_pm_route_topic", AsyncMock(return_value={"topic_relation": "continue"}))
    req = chat.GroupBoardRequest(message="片头", agents=["DevAgent"], force_ask_agent="DevAgent")
    generator = chat._group_board_pm_generator if mode == "pm" else chat._group_board_generator
    async with aclosing(generator("studio", {}, req)) as stream:
        async for chunk in stream:
            if chunk.startswith(b"event: board_update\n"):
                update = json.loads(chunk.decode().split("data: ", 1)[1])
                break
        else:
            pytest.fail("缺少 board_update")
    save.assert_awaited_once_with(board)
    assert update["changed_sections"] == ["decisions"] and update["board"] == board
    assert len(board["proposals"]) == 1 and board["decisions"][0]["content"] == "采用远景"
    prompt = client.chat_json.await_args.args[0][0]["content"]
    assert "proposals:\n  - [DevAgent] 远景" in prompt
