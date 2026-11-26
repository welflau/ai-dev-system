"""实际 /app：发送前、模型尚未结束的流式草稿、刷新后的历史消息。"""
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import urlsplit

from playwright.async_api import expect
from 代码重构_群聊网页测试工具 import Database, P, PATH, ROOT, S, chat, db, frontend_pages, group_page, seed_project, serve

OUT = Path(__file__).with_suffix("")
AGENT = "DevAgent"
REQUEST = "给开场镜头加一句导演提示，保留原来的引号和换行。"
PUBLIC = '镜头提示："先看远景"。\n第二行：准备开拍 🎬'
PRIVATE_SAMPLE = "排版样本里的同名字段"
CONCLUSION = "按这两行提示进入分镜绘制。"


async def exercise(origin, resume):
    async with group_page(origin) as page:
        draft = page.locator("#groupChatMessages .group-board-draft")
        group = page.locator("#groupChatMessages")
        bubble = group.locator(".group-agent-msg .chat-msg-bubble", has_text="先看远景")
        await expect(page.locator("#groupBoardSidebar")).to_contain_text("核对导演提示的两行文字")
        await expect(bubble).to_have_count(0)
        await page.locator("#chatInput").fill(REQUEST)
        await page.screenshot(path=str(OUT) + "_01_发送前.png", animations="disabled")

        try:
            async with page.expect_response(lambda r: r.request.method == "POST" and urlsplit(r.url).path == PATH) as post:
                await page.locator("#chatSendBtn").click()
            response = await post.value
            assert response.ok and response.headers["content-type"].startswith("text/event-stream")
            await expect(draft).to_have_text(PUBLIC)
            assert await draft.text_content() == PUBLIC
            await expect(bubble).to_have_count(0)
            await expect(group).not_to_contain_text(PRIVATE_SAMPLE)
            await page.screenshot(path=str(OUT) + "_02_流式草稿.png", animations="disabled")
        finally:
            resume.set()

        events = [(block.splitlines()[0][7:], json.loads(block.split("\ndata: ", 1)[1]))
                  for block in (await response.body()).decode().split("\n\n") if block.startswith("event: ")]
        content = [data["delta"] for event, data in events if event == "agent_stream" and data["kind"] == "content"]
        assert "".join(content) == PUBLIC and len(content) > 1
        assert [data["content"] for event, data in events if event == "agent_message"] == [PUBLIC]
        await expect(group.locator(".group-board-converge", has_text=CONCLUSION)).to_be_visible()
        await expect(draft).to_have_count(0)
        await expect(bubble).to_have_text(PUBLIC, use_inner_text=True)
        assert (await bubble.inner_text()).strip() == PUBLIC
        await page.reload(wait_until="domcontentloaded")
        await page.locator("#chatModeGroup").click()
        await expect(bubble).to_have_text(PUBLIC, use_inner_text=True)
        assert (await bubble.inner_text()).strip() == PUBLIC
        await expect(group.locator(".group-board-converge", has_text=CONCLUSION)).to_be_visible()
        await expect(draft).to_have_count(0)
        await expect(group).not_to_contain_text(PRIVATE_SAMPLE)
        await page.screenshot(path=str(OUT) + "_03_刷新后.png", animations="disabled")
        print(f"Edge /app: {len(content)} content deltas; paused draft, final SSE and reloaded bubble verified.")


async def main():
    resume = asyncio.Event()

    async def stream(*_):
        # 每个独立转义序列都可能横跨分片。在正文结束引号之前暂停，截图时不能已有最终气泡。
        text = json.dumps({"metadata": {"public_message": PRIVATE_SAMPLE}, "public_message": PUBLIC})
        for i in range(0, len(text) - 2, 5):
            yield {"type": "text_delta", "delta": text[i:min(i + 5, len(text) - 2)]}
        await asyncio.wait_for(resume.wait(), timeout=30)
        yield {"type": "text_delta", "delta": text[-2:]}

    client = SimpleNamespace(api_format="cli", _call_cli_stream=stream)
    model = SimpleNamespace(llm_client=client, get_effective_llm_client=AsyncMock(return_value=client),
                            set_llm_context=lambda **kw: None, clear_llm_context=lambda: None)
    decide = AsyncMock(side_effect=[{"action": "ask", "targets": [AGENT], "question": REQUEST},
                                    {"action": "conclude", "conclusion": CONCLUSION}])
    store = Database(":memory:")
    await store.connect()
    try:
        with patch.object(db, "_db", store._db), patch.object(db, "_write_lock", store._write_lock), \
                patch.object(frontend_pages, "frontend_dir", ROOT / "frontend"), patch.dict(sys.modules, llm_client=model), \
                patch.object(chat, "_pm_route_topic", AsyncMock(return_value={"topic_relation": "continue"})), \
                patch.object(chat, "_pm_decide", decide):
            await seed_project(store)
            await chat._save_chat_message(P, "user", "今天确认开场分镜的导演提示。", session_id=S)
            board = chat._empty_board(S, P, "开场镜头")
            board["goal"] = {"goal": "核对导演提示的两行文字"}
            await chat._save_blackboard(board)
            async with serve() as origin:
                await exercise(origin, resume)
    finally:
        await store.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
