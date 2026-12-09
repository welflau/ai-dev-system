"""群聊单人、全局与多人请求复用提示词；模型和消息存储均使用替身。"""
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from api import chat


@pytest.fixture
def env(monkeypatch):
    calls=[]
    async def respond(messages,**kw):
        system=messages[0]["content"]
        calls.append((system,messages,kw))
        if "150 字以内" in system and "你是 TestAgent" in system:
            raise RuntimeError("test model unavailable")
        return "  回复  "
    model=SimpleNamespace(chat=respond)
    monkeypatch.setitem(sys.modules,"llm_client",SimpleNamespace(llm_client=model,set_llm_context=lambda **_:None,clear_llm_context=lambda:None))
    monkeypatch.setattr(chat.project_repo,"get_project",AsyncMock(return_value={"id":"p","name":"studio"}))
    monkeypatch.setattr(chat,"_build_project_context",AsyncMock(return_value={"recent_requirements":[{"id":"r","title":"目标","status":"open"}]}))
    save=AsyncMock()
    monkeypatch.setattr(chat,"_save_chat_message",save)
    return calls,save


@pytest.mark.asyncio
@pytest.mark.parametrize("global_chat",[False,True])
async def test_mention_routing_history_images_and_recording(env,global_chat):
    calls,save=env
    history=[chat.ChatMessage(role="user",content=str(i)) for i in range(13)]
    req=chat.GroupChatRequest(message="测试数据",images=["data:image/png;base64,eA=="],chat_session_id="s",history=history)
    data=await chat.global_group_chat(req) if global_chat else await chat.group_chat("p",req)
    assert (data.agent,data.reply)==("TestAgent","回复")
    system,messages,opts=calls[0]
    assert ("全局模式" in system) is global_chat and ("目标" in system) is not global_chat
    assert len(messages)==12 and messages[1]["content"]=="3"
    assert messages[-1]["content"][0]["source"]["data"]=="eA=="
    assert save.await_count==2 and save.await_args.args[:2]==("__global__" if global_chat else "p","assistant")


@pytest.mark.asyncio
async def test_group_all_preserves_member_order_when_one_model_fails(env):
    reply=await chat.group_chat_all("p",chat.GroupChatRequest(message="hello"))
    assert [(r.agent,r.reply) for r in reply.replies]==[("OrchestratorAgent","回复"),("DevAgent","回复"),("TestAgent","（暂时无法回复）")]
    chat._build_project_context.assert_awaited_once()
    env[1].assert_not_awaited()
