"""验证真实 PM 调用所见的提示：话题、上下文窗口和用户原题在多个动作间的传递。"""
import json
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from api import chat

REQUEST = "字幕停留多久才够小朋友读完？"
GOAL = "确定片头节奏"
TOPIC = "绘本片头"
OPINION = "建议停留三秒。"
ASK = {"action": "ask", "targets": ["DevAgent"], "question": "请给出时长建议。"}
SUMMARY = {"action": "summarize", "summary": "已确定开场使用远景。"}
CONCLUDE = {"action": "conclude", "conclusion": "字幕停留三秒。"}
REPLY = {"public_message": OPINION}
PENDING = "## 用户介入（最高优先级）"
ORIGINAL = "## 本轮用户原题"


@pytest.fixture
def board():
    data = chat._empty_board("storyboard", "studio", TOPIC)
    data.update(goal={"goal": GOAL, "acceptance_criteria": ["字幕可读"]},
                topic_nodes=[{"title": f"归档{i}号"} for i in range(10)],
                facts=[{"agent": "DevAgent", "content": "开场是远景"}],
                summary=[{"author": "PM", "content": f"旧小结{i}号"} for i in range(7)])
    return data


@pytest.fixture
def run_pm(monkeypatch, board):
    async def run(*responses, closing=None, **req_options):
        model = SimpleNamespace(chat_json=AsyncMock(side_effect=[{"topic_relation": "continue"}, *responses]),
                                chat=AsyncMock(side_effect=closing) if isinstance(closing, Exception)
                                else AsyncMock(return_value=closing))
        monkeypatch.setitem(sys.modules, "llm_client", SimpleNamespace(
            llm_client=model, get_effective_llm_client=AsyncMock(return_value=model),
            set_llm_context=lambda **kw: None, clear_llm_context=lambda: None))
        monkeypatch.setattr(chat, "_load_blackboard", AsyncMock(return_value=board))
        monkeypatch.setattr(chat, "_save_blackboard", AsyncMock())
        monkeypatch.setattr(chat, "_save_chat_message", AsyncMock())
        monkeypatch.setattr(chat.db, "execute", AsyncMock())
        req = chat.GroupBoardRequest(message=req_options.pop("message", REQUEST), agents=["DevAgent"], **req_options)
        events = []
        async for block in chat._group_board_pm_generator("studio", {"name": "绘本工作室"}, req):
            name, payload = block.decode().strip().split("\ndata: ", 1)
            events.append((name.removeprefix("event: "), json.loads(payload)))
        return model, events
    return run


@pytest.fixture
def run_turn(run_pm):
    async def run(*responses, **req_options):
        model, events = await run_pm(*responses, **req_options)
        model.chat.assert_not_awaited()
        messages = [call.args[0] for call in model.chat_json.await_args_list]
        assert events[-1] == ("message_done", {"turn_id": events[0][1]["turn_id"], "full_text": CONCLUDE["conclusion"]})
        return messages, events
    return run


@pytest.mark.asyncio
async def test_topic_and_decision_see_different_context(run_turn):
    (route, decide), _ = await run_turn(CONCLUDE)
    topic = route[0]["content"]
    assert f"## 当前话题\n{TOPIC}" in topic and "绘本工作室" in topic
    assert [ln.strip()[2:] for ln in topic.splitlines() if ln.startswith("  - 归档")] == [
        f"归档{i}号" for i in range(2, 10)]
    assert route[1] == {"role": "user", "content": REQUEST}
    prompt = decide[0]["content"]
    for item in (GOAL, "字幕可读", "[DevAgent] 开场是远景", f"{PENDING}\n{REQUEST}"):
        assert item in prompt
    assert [ln.strip() for ln in prompt.splitlines() if "旧小结" in ln] == [
        f"- [PM] 旧小结{i}号" for i in range(2, 7)]
    assert "归档9号" not in prompt and "## 最近发言" not in prompt


def test_recent_public_speech_window(board):
    transcript = [f"[DevAgent] 发言{i}号" for i in range(8)]
    view = chat._pm_state_view(board, transcript, "")
    assert view.split("## 最近发言\n")[1].splitlines() == transcript[-6:]
    assert PENDING not in view and ORIGINAL not in view


@pytest.mark.asyncio
async def test_summary_is_not_a_reply_and_reply_keeps_original_question(run_turn):
    (_, first, after_summary, _, after_answer), events = await run_turn(SUMMARY, ASK, REPLY, CONCLUDE)
    assert [d["action"] for k, d in events if k == "pm_action"] == ["summarize", "ask", "conclude"]
    for messages in (first, after_summary):
        assert f"{PENDING}\n{REQUEST}" in messages[0]["content"]
    assert SUMMARY["summary"] in after_summary[0]["content"]
    prompt = after_answer[0]["content"]
    assert f"{ORIGINAL}\n{REQUEST}" in prompt and PENDING not in prompt
    assert "## 最近发言\n[DevAgent] " + OPINION in prompt


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [None, {"thought": "只作内部记录"}, {"public_message": "  "},
                                   {"public_message": "（本轮未给出观点）"}])
async def test_empty_or_private_reply_leaves_question_pending(run_turn, reply):
    (_, _, after_empty, _, after_public), events = await run_turn(reply, ASK, REPLY, CONCLUDE, force_ask_agent="DevAgent")
    assert f"{PENDING}\n{REQUEST}" in after_empty[0]["content"]
    assert f"{ORIGINAL}\n{REQUEST}" in after_public[0]["content"]
    assert [d["content"] for k, d in events if k == "agent_message"] == ["（本轮未给出观点）", OPINION]


@pytest.mark.asyncio
@pytest.mark.parametrize("asked", [True, False], ids=["agent-round-limit", "pm-decision-limit"])
async def test_limit_passes_public_context_to_final_message(run_pm, board, asked):
    private = "仅供内部复核"
    closing = "仍需验证可读性。"
    actions = (SUMMARY, ASK, {**REPLY, "thought": private}) if asked else (SUMMARY, SUMMARY)
    model, events = await run_pm(*actions, closing=f"  {closing}\n", max_agent_rounds=1, max_pm_decisions=2)
    model.chat.assert_awaited_once()
    system, user = model.chat.await_args.args[0]
    prompt = system["content"]
    assert user == {"role": "user", "content": REQUEST}
    for item in (GOAL, "字幕可读", "[DevAgent] 开场是远景", SUMMARY["summary"]):
        assert item in prompt
    assert (OPINION in prompt) is asked
    assert "旧小结0号" not in prompt and private not in prompt
    assert PENDING not in prompt and "继续追问" not in prompt
    assert [k for k, _ in events][-3:] == ["converge_begin", "converge", "message_done"]
    assert events[-2][1]["content"] == events[-1][1]["full_text"] == closing
    saved = chat._save_chat_message.await_args
    assert saved.args[2] == closing and saved.kwargs["action"]["type"] == "group_board_summary"
    assert board["decisions"] == []  # 到上限不能把建议自动记为共识


@pytest.mark.asyncio
async def test_image_only_request_reaches_final_model(run_pm):
    model, _ = await run_pm(SUMMARY, SUMMARY, message="", images=["data:image/png;base64,AA=="],
                            max_pm_decisions=2, closing="图中细节待核实。")
    user = model.chat.await_args.args[0][1]
    assert user == model.chat_json.await_args_list[0].args[0][1]
    assert user["content"][0]["type"] == "image"


@pytest.mark.asyncio
@pytest.mark.parametrize("closing", ["  \n", RuntimeError("sample provider failure")], ids=["empty", "error"])
async def test_failed_closing_is_a_notice_not_a_conclusion(run_pm, board, closing):
    _, events = await run_pm(ASK, REPLY, closing=closing, max_agent_rounds=1)
    assert [k for k, _ in events][-3:] == ["converge_begin", "error", "message_done"]
    assert not any(k == "converge" for k, _ in events)
    assert events[-1][1]["full_text"] == ""
    notice = events[-2][1]["message"]
    assert "未生成结论" in notice and "sample provider failure" not in notice
    member, final = chat._save_chat_message.await_args_list[-2:]
    assert member.args[2] == OPINION and member.kwargs["kind"] == "utterance"
    assert final.args[2] == notice and final.kwargs["action"]["type"] == "group_board_incomplete"
    assert board["decisions"] == [] and all(s["content"] != notice for s in board["summary"])
    assert "incomplete" in chat.db.execute.await_args.args[1]
