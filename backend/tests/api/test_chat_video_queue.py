"""聊天即时生视频：确认卡入队、后台任务与结果事件。不调用供应商。"""
import asyncio
import json
import sqlite3
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import HTTPException

import chat_video
from api import chat
from database import Database


@pytest_asyncio.fixture
async def env(monkeypatch):
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        await db.insert("projects", dict(id="p", name="p", created_at="now", updated_at="now"))
        cards = {
            "card-p": ("p", "generate_video"),
            "card-g": ("__global__", "generate_video"),
            "card-img": ("p", "generate_image"),
        }
        for mid, (pid, kind) in cards.items():
            await db.insert("chat_messages", dict(
                id=mid, project_id=pid, role="assistant", content="生视频参数卡", session_id="s",
                action_type=kind, action_state="pending", created_at="now"))
        background = AsyncMock()
        monkeypatch.setattr(chat_video, "db", db)
        monkeypatch.setattr(chat, "db", db)
        monkeypatch.setattr(chat_video, "_run", background)
        yield db, background
    finally:
        await db.disconnect()


def confirm(**kw):
    return chat.ConfirmGenerateVideoRequest(prompt="长安城无人机视角", **kw)


async def settle():
    for _ in range(4):
        await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_confirm_queues_once_and_marks_card(env):
    db, background = env
    first, second = await asyncio.gather(*(
        chat.confirm_generate_video("p", confirm(message_id="card-p", session_id="s")) for _ in range(2)))
    assert first == second and first["request_id"] in first["tag"]
    row = await chat_video.get_request(db, first["request_id"])
    assert (row["status"], row["provider"], row["duration"], row["aspect_ratio"], row["resolution"]) == (
        "waiting", "lightai", 5, "16:9", "720p")
    assert (row["project_id"], row["session_id"], row["message_id"]) == ("p", "s", "card-p")
    saved = await db.fetch_one("SELECT action_state,action_result FROM chat_messages WHERE id='card-p'")
    assert (saved["action_state"], json.loads(saved["action_result"])["tag"]) == ("executed", first["tag"])
    await settle()
    background.assert_awaited_once_with(first["request_id"])


@pytest.mark.asyncio
async def test_card_ownership_session_and_state_are_enforced(env):
    db, background = env
    await db.execute("UPDATE chat_messages SET action_state='cancelled' WHERE id='card-p'")
    await db.execute("UPDATE chat_messages SET action_state='cancelled' WHERE id='card-g'")
    cases = [
        (lambda: chat.confirm_generate_video("q", confirm(message_id="card-p", session_id="s")), 404),
        (lambda: chat.confirm_generate_video("p", confirm(message_id="card-p", session_id="other")), 404),
        (lambda: chat.confirm_generate_video("p", confirm(message_id="card-p", session_id="s")), 409),
        (lambda: chat.confirm_generate_video("p", confirm(message_id="card-img", session_id="s")), 409),
        (lambda: chat.global_confirm_generate_video(confirm(message_id="card-p", session_id="s")), 404),
        (lambda: chat.global_confirm_generate_video(confirm(message_id="card-g", session_id="s")), 409),
    ]
    for index, (call, code) in enumerate(cases):
        with pytest.raises(HTTPException) as error:
            await call()
        assert error.value.status_code == code, f"case {index}: HTTP {error.value.status_code} {error.value.detail}"
    assert not await db.fetch_all("SELECT id FROM video_requests")
    background.assert_not_awaited()


@pytest.mark.asyncio
async def test_global_card_queues_without_project(env):
    db, background = env
    res = await chat.global_confirm_generate_video(
        confirm(message_id="card-g", session_id="s", provider="minimax_h3", duration=8, resolution="1080p"))
    row = await chat_video.get_request(db, res["request_id"])
    assert (row["project_id"], row["provider"], row["duration"], row["resolution"]) == ("", "minimax_h3", 8, "1080p")
    await settle()
    assert (await chat.global_video_status(res["request_id"]))["status"] == "waiting"
    with pytest.raises(HTTPException) as error:
        await chat.video_request_status("p", res["request_id"])
    assert error.value.status_code == 404


@pytest.mark.asyncio
async def test_card_write_failure_rolls_back_request(env):
    db, background = env
    await db.execute("CREATE TRIGGER deny BEFORE UPDATE ON chat_messages BEGIN SELECT RAISE(ABORT,'deny'); END")
    with pytest.raises(sqlite3.IntegrityError, match="deny"):
        await chat.confirm_generate_video("p", confirm(message_id="card-p", session_id="s"))
    assert not await db.fetch_all("SELECT id FROM video_requests")
    background.assert_not_awaited()
    # 不带卡片的请求不碰 chat_messages
    await chat.confirm_generate_video("p", confirm())
    assert len(await db.fetch_all("SELECT id FROM video_requests")) == 1


@pytest.mark.asyncio
async def test_invalid_options_are_normalized(env):
    db, background = env
    res = await chat.confirm_generate_video("p", confirm(
        provider="unknown", duration=99, aspect_ratio="7:3", resolution="4k"))
    row = await chat_video.get_request(db, res["request_id"])
    assert (row["provider"], row["duration"], row["aspect_ratio"], row["resolution"]) == ("lightai", 15, "16:9", "720p")
    with pytest.raises(HTTPException) as error:
        await chat.confirm_generate_video("p", chat.ConfirmGenerateVideoRequest(prompt="   "))
    assert error.value.status_code == 400
    assert chat_video.normalize_options({"duration": "abc", "aspect_ratio": "9:16"})["duration"] == 5
    assert chat_video.normalize_options({"duration": 2})["duration"] == chat_video.MIN_DURATION


@pytest.mark.asyncio
async def test_first_frame_comes_from_latest_session_upload(env, tmp_path):
    db, background = env
    with pytest.raises(HTTPException) as error:
        await chat.confirm_generate_video("p", confirm(message_id="card-p", session_id="s", use_image=True))
    assert error.value.status_code == 400
    for name in ("old.png", "new.png"):
        target = tmp_path / name
        target.write_bytes(b"\x89PNG")
        await db.insert("session_materials", dict(
            id="m-" + name, session_id="s", project_id="p", name=name, mime="image/png",
            rel_path=str(target), origin="upload", status="scratch",
            created_at="2026-01-0%d" % (1 if name == "old.png" else 2), updated_at="2026-01-01"))
    await db.insert("session_materials", dict(
        id="m-doc", session_id="s", project_id="p", name="a.txt", mime="text/plain",
        rel_path=str(tmp_path / "a.txt"), origin="upload", status="scratch", created_at="2026-01-03",
        updated_at="2026-01-03"))
    res = await chat.confirm_generate_video("p", confirm(message_id="card-p", session_id="s", use_image=True))
    assert (await chat_video.get_request(db, res["request_id"]))["first_frame"] == str(tmp_path / "new.png")


@pytest_asyncio.fixture
async def generated(monkeypatch, tmp_path):
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        monkeypatch.setattr(chat_video, "db", db)
        monkeypatch.setattr(chat_video, "GENERATED_DIR", tmp_path / "generated-videos")
        published = AsyncMock()
        monkeypatch.setattr(chat_video.event_manager, "publish_to_project", published)
        monkeypatch.setattr(chat_video.event_manager, "publish", published)
        yield db, published
    finally:
        await db.disconnect()


async def queued(db, **fields):
    row = dict(
        id="VID-1", project_id="p", provider="lightai", prompt="一段视频", first_frame="",
        duration=5, aspect_ratio="16:9", resolution="720p", session_id="s", message_id="m",
        created_at="2026-01-01T00:00:00", updated_at="2026-01-01T00:00:00")
    row.update(fields)
    await chat_video._enqueue(row, confirm_card=False)


@pytest.mark.asyncio
async def test_background_run_publishes_result(generated, monkeypatch):
    db, published = generated
    await queued(db)

    async def fake_generate(row):
        chat_video.GENERATED_DIR.mkdir(parents=True, exist_ok=True)
        (chat_video.GENERATED_DIR / f"{row['id']}.mp4").write_bytes(b"video")
        return {"task_id": "T-1"}

    monkeypatch.setattr(chat_video, "_generate", fake_generate)
    await chat_video._run("VID-1")
    row = await chat_video.get_request(db, "VID-1")
    assert (row["status"], row["result_url"], row["external_task_id"]) == ("done", "/generated-videos/VID-1.mp4", "T-1")
    published.assert_awaited_once_with("p", "video_generated", {
        "request_id": "VID-1", "message_id": "m", "session_id": "s", "status": "done",
        "provider": "lightai", "duration": 5, "aspect_ratio": "16:9", "resolution": "720p",
        "result_url": "/generated-videos/VID-1.mp4", "error": "",
        "created_at": "2026-01-01T00:00:00", "updated_at": row["updated_at"]})


@pytest.mark.asyncio
async def test_background_failure_and_timeout_are_reported(generated, monkeypatch):
    db, published = generated
    await queued(db, id="VID-2")

    async def boom(row):
        raise ValueError("鼠鼠工具任务失败")

    monkeypatch.setattr(chat_video, "_generate", boom)
    await chat_video._run("VID-2")
    row = await chat_video.get_request(db, "VID-2")
    assert (row["status"], row["error"]) == ("failed", "鼠鼠工具任务失败")
    assert published.await_args.args[2]["result_url"] == ""

    await queued(db, id="VID-3", project_id="")   # 全局会话：走 global 频道
    monkeypatch.setattr(chat_video, "VIDEO_TIMEOUT_S", 0.01)

    async def slow(row):
        await asyncio.sleep(1)

    monkeypatch.setattr(chat_video, "_generate", slow)
    await chat_video._run("VID-3")
    row = await chat_video.get_request(db, "VID-3")
    assert row["status"] == "failed" and "超时" in row["error"]
    assert published.await_args.args[:2] == ("global", "video_generated")


@pytest.mark.asyncio
async def test_provider_parameters(generated, monkeypatch, tmp_path):
    db, _ = generated
    calls = {}

    async def fake_provider(provider, **kw):
        calls[provider] = kw
        return {"task_id": "T"}

    import cloud_video.client as cloud
    monkeypatch.setattr(cloud, "generate_video_with_provider", fake_provider)
    import cloud_video.lightai as lightai
    uploads = AsyncMock(side_effect=lambda path: "https://cos/x.png")
    monkeypatch.setattr(lightai, "resolve_media_url", uploads)
    frame = tmp_path / "frame.png"
    frame.write_bytes(b"\x89PNGabc")
    base = dict(id="VID-9", project_id="p", prompt="p", first_frame=str(frame), duration=5,
                aspect_ratio="9:16", resolution="480p", session_id="s", message_id="m")

    await chat_video._generate({**base, "provider": "minimax_h3"})
    (h3,) = [v for k, v in calls.items() if k == "minimax_h3"]
    file = h3["files"][0]
    assert (file.field, file.mime, file.data) == ("first_frame", "image/png", b"\x89PNGabc")
    assert (h3["aspect_ratio"], h3["resolution"], h3["duration"]) == ("9:16 (Portrait Widescreen)", "0.4", 5)
    assert h3["dest"].name == "VID-9.mp4" and "lightai_req" not in h3
    uploads.assert_not_awaited()

    await chat_video._generate({**base, "provider": "lightai"})
    (lai,) = [v for k, v in calls.items() if k == "lightai"]
    assert lai["lightai_req"] == {"duration": 5, "aspect_ratio": "9:16", "first_frame": "https://cos/x.png"}
    assert "aspect_ratio" not in lai and "files" not in lai   # 可灵只认 lightai_req，不混 H3 的专有参数

    uploads.side_effect = lambda path: ""
    with pytest.raises(ValueError, match="上传到 LightAI 失败"):
        await chat_video._generate({**base, "provider": "lightai"})


@pytest.mark.asyncio
async def test_restart_marks_interrupted_failed(generated):
    db, _ = generated
    await queued(db, id="VID-a", status="running")
    await queued(db, id="VID-b", status="done")
    assert await chat_video.fail_interrupted() == 1
    rows = {r["id"]: r for r in await db.fetch_all("SELECT id,status,error FROM video_requests")}
    assert rows["VID-a"]["status"] == "failed" and "重启" in rows["VID-a"]["error"]
    assert rows["VID-b"]["status"] == "done"


@pytest.mark.asyncio
async def test_tool_and_mcp_card_share_one_schema():
    from actions.chat.generate_video import GenerateVideoAction
    from services.chat import mcp_cards
    import ads_data_mcp_server as mcp_server

    tool = GenerateVideoAction().tool_schema
    assert set(tool["input_schema"]["properties"]) == {"prompt", "duration", "aspect_ratio", "resolution", "provider", "use_image"}
    result = await GenerateVideoAction().run({"prompt": " 无人机视角 ", "duration": 60, "use_image": True})
    assert result.success and result.data["type"] == "generate_video"
    assert (result.data["duration"], result.data["use_image"]) == (15, True)

    drafted = await mcp_cards.draft(None, "p", "generate_video", {"prompt": "海面", "provider": "minimax_h3"})
    assert drafted["action"]["type"] == "generate_video" and drafted["action"]["provider"] == "minimax_h3"
    assert (await mcp_cards.draft(None, "p", "generate_video", {}))["status"] == "error"
    assert "生视频参数卡" in mcp_cards.history_text(drafted["action"])

    server_tool = next(t for t in mcp_server.mcp._tool_manager.list_tools() if t.name == "generate_video")
    assert set(server_tool.parameters["properties"]) == {"prompt", "duration", "aspect_ratio", "resolution", "provider", "use_image"}
