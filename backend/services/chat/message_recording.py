"""聊天记录写入、图片附件与模型配置快照。"""
import json
import logging
from typing import Optional

from llm.public_config import model_config
from repositories import chat_recording
from utils import generate_id, now_iso

logger = logging.getLogger("chat")


async def snapshot_model(role: str) -> dict:
    """assistant 消息快照当时 LLM 配置（按 agent 上下文解析）；user 消息不写。"""
    if role != "assistant":
        return {"api_format": None, "cli_type": None, "llm_model": None}
    try:
        from llm_client import get_effective_llm_client
        view = model_config(await get_effective_llm_client())
        api_format = view.api_format or None
        cli_type = (view.cli_type or None) if api_format == "cli" else None
        return {"api_format": api_format, "cli_type": cli_type, "llm_model": view.display_model or None}
    except Exception:
        return {"api_format": None, "cli_type": None, "llm_model": None}


async def record_message(
    db, save_images, snapshot_model,
    project_id: str,
    role: str,
    content: str,
    action: dict = None,
    images: list = None,       # base64 data URL 列表（原始图片）
    saved_urls: list = None,   # 已保存的图片 URL 列表（优先使用，避免重复保存）
    session_id: str = "default",  # v0.20 多会话
    thinking: list = None,     # v0.20 思考步骤 [{tool, args_hint, summary}, ...]
    turn_id: Optional[str] = None,  # 本轮对话 ID：trace 页面靠它把消息和 LLM/工具调用 JOIN 起来
    speaker: Optional[str] = None,  # 多 Agent 群聊：发言人（user / DevAgent / ...）
    kind: Optional[str] = None,     # 多 Agent 群聊：消息类型（message / utterance / system）
):
    """保存聊天消息到数据库，图片保存为文件"""
    msg_id = generate_id("MSG")

    # 优先使用已保存的 URL，否则从 base64 保存
    if saved_urls is not None:
        image_urls = saved_urls
    else:
        image_urls = await save_images(project_id, images) if images else []

    # 确保 session 存在；若是首条用户消息则更新会话标题
    eff_session = session_id or "default"
    # 全局聊天用 __global__ 做消息 project_id，但 session 本身 project_id=None
    session_project_id = None if project_id == "__global__" else project_id
    llm_meta = await snapshot_model(role)

    await chat_recording.append(db, {
        "id": msg_id,
        "project_id": project_id,
        "role": role,
        "content": content,
        "action_type": action.get("type") if action else None,
        "action_data": json.dumps(action, ensure_ascii=False) if action else None,
        "images_json": json.dumps(image_urls, ensure_ascii=False) if image_urls else None,
        "thinking_json": json.dumps(thinking, ensure_ascii=False) if thinking else None,
        "session_id": eff_session,
        "turn_id": turn_id,
        "speaker": speaker,
        "kind": kind,
        "api_format": llm_meta["api_format"],
        "cli_type": llm_meta["cli_type"],
        "llm_model": llm_meta["llm_model"],
        "created_at": now_iso(),
    })
    if image_urls:
        try:
            from materials.registry import material_registry
            await material_registry.attach_urls(
                session_id=eff_session,
                project_id=session_project_id,
                urls=image_urls,
                origin="upload",
                message_id=msg_id,
            )
        except Exception as e:
            logger.debug("登记会话图片失败: %s", e)
    if role == "user" and content and "【附件" in content:
        try:
            from materials.registry import material_registry
            await material_registry.attach_inline_docs(
                session_id=eff_session,
                project_id=session_project_id,
                content=content,
                message_id=msg_id,
            )
        except Exception as e:
            logger.debug("登记会话附件失败: %s", e)
    return msg_id


async def record_global_reply(req, result, thinking, save_message, copy_history):
    # v0.20 保存全局聊天消息到 DB（project_id='__global__'，session 关联）
    if req.chat_session_id:
        try:
            await save_message(
                "__global__", "user", req.message,
                images=req.images, session_id=req.chat_session_id,
            )
            action = result.action or (result.actions[0] if result.actions else None)
            await save_message(
                "__global__", "assistant", result.reply,
                action=action, session_id=req.chat_session_id, thinking=thinking,
            )
            # v0.20：若本轮创建了新项目，把全局 session 的消息复制到新项目
            new_pid = None
            if action and action.get("type") == "project_created":
                new_pid = action.get("project_id")
            if not new_pid and result.actions:
                for a in result.actions:
                    if isinstance(a, dict) and a.get("type") == "project_created":
                        new_pid = a.get("project_id")
                        break
            if new_pid and req.chat_session_id:
                try:
                    await copy_history(req.chat_session_id, new_pid)
                except Exception as _ce:
                    logger.warning("复制全局 session 到项目失败: %s", _ce)
        except Exception as _e:
            logger.warning("全局聊天消息保存失败: %s", _e)
