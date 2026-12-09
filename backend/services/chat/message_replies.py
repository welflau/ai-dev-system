"""非流式聊天的项目 Agent、旧协议和全局 Agent 回复。"""
import logging

from runtime_facade import registered_agents
from repositories import projects as project_repo
from services.chat.message_content import _build_user_content
from services.chat.project_prompt import render as _build_system_prompt
from services.chat.legacy_protocol import clean_action_tags as _clean_action_tags

logger = logging.getLogger("chat")


async def legacy_reply(
    project_id: str,
    project: dict,
    project_context: dict,
    req, *, parse_action, save_images, save_message,
):
    """旧路径：LLM + [ACTION:XXX] 文本协议 + parse_action 分发
    保留为新路径的降级兜底；P4 会随 _execute_* 一起清理
    """
    from llm_client import llm_client, set_llm_context, clear_llm_context

    # 构建消息
    system_prompt = _build_system_prompt(project, project_context)
    messages = [{"role": "system", "content": system_prompt}]

    if req.history:
        for msg in req.history[-20:]:
            messages.append({"role": msg.role, "content": msg.content})

    messages.append({"role": "user", "content": _build_user_content(req.message, req.images)})

    set_llm_context(
        project_id=project_id,
        agent_type="ChatAssistant",
        action="global_chat",
    )

    try:
        response = await llm_client.chat(messages, temperature=0.7, max_tokens=16000)

        has_action_tag = "[ACTION:" in response
        action_result = await parse_action(project_id, project, response)
        logger.info("聊天指令解析: has_tag=%s, result_type=%s", has_action_tag, action_result.get("type") if action_result else "None")

        saved_image_urls = None
        if action_result and action_result.get("type") in ("confirm_requirement", "confirm_bug") and req.images:
            saved_image_urls = await save_images(project_id, req.images)
            if saved_image_urls:
                action_result["images"] = saved_image_urls

        clean_reply = _clean_action_tags(response)
        if not clean_reply:
            if action_result and action_result.get("type") == "document_generated":
                clean_reply = f"文档「{action_result.get('title', action_result.get('path', '文档'))}」已生成。"
            elif action_result and action_result.get("message"):
                clean_reply = action_result["message"]
            else:
                clean_reply = "操作已完成。"

        _sid = req.chat_session_id or "default"
        if saved_image_urls is not None:
            await save_message(project_id, "user", req.message, saved_urls=saved_image_urls, session_id=_sid)
        else:
            await save_message(project_id, "user", req.message, images=req.images, session_id=_sid)
        await save_message(project_id, "assistant", clean_reply, action=action_result, session_id=_sid)

        return {"reply": clean_reply, "action": action_result}

    finally:
        clear_llm_context()


async def project_reply(
    project_id: str,
    project: dict,
    project_context: dict,
    req, *, load_history, save_images, save_message,
):
    """新路径：走 ChatAssistantAgent + tool_use（默认路径）"""
    registry = registered_agents()

    agent_cls = registry.get("ChatAssistant")
    if not agent_cls:
        # 注册失败属于可自愈范围，抛一般异常让外层降级接手
        raise RuntimeError("ChatAssistant agent 未注册")
    agent = agent_cls()

    _sid_for_history = req.chat_session_id
    if _sid_for_history:
        # Session Resume：从 DB 读持久化历史，刷新/切换后仍可恢复
        history_list = await load_history(_sid_for_history, project_id)
    else:
        # 兜底：用前端传来的 history（全局聊天、无 session_id 的旧版前端）
        history_list = [{"role": m.role, "content": m.content} for m in (req.history or [])]

    agent_result = await agent.chat(
        user_message=req.message,
        images=req.images,
        history=history_list,
        project=project,
        project_context=project_context,
    )

    reply = agent_result.get("reply") or "操作已完成。"
    action_result = agent_result.get("action")

    logger.info(
        "ChatAssistantAgent 返回: action_type=%s",
        (action_result or {}).get("type") if action_result else "None",
    )

    saved_image_urls = None
    if action_result and action_result.get("type") in ("confirm_requirement", "confirm_bug") and req.images:
        saved_image_urls = await save_images(project_id, req.images)
        if saved_image_urls:
            action_result["images"] = saved_image_urls

    _sid = req.chat_session_id or "default"
    _thinking = agent_result.get("thinking_steps") if isinstance(agent_result, dict) else None
    if saved_image_urls is not None:
        await save_message(project_id, "user", req.message, saved_urls=saved_image_urls, session_id=_sid)
    else:
        await save_message(project_id, "user", req.message, images=req.images, session_id=_sid)
    await save_message(project_id, "assistant", reply, action=action_result, session_id=_sid, thinking=_thinking)

    return {"reply": reply, "action": action_result}


async def global_reply(db, req, thinking_queues):
    """新路径：ChatAssistantAgent.chat_global() + tool_use。"""
    registry = registered_agents()
    agent_cls = registry.get("ChatAssistant")
    if not agent_cls:
        raise RuntimeError("ChatAssistant agent 未注册")
    agent = agent_cls()

    projects = await project_repo.brief_for_chat(db)

    history = [{"role": m.role, "content": m.content} for m in (req.history or [])]

    result = await agent.chat_global(
        user_message=req.message,
        images=req.images,
        history=history,
        projects_brief=projects,
        session_id=req.session_id,
    )
    # 请求完成后关闭思考日志队列
    if req.session_id:
        q = thinking_queues.get(req.session_id)
        if q:
            await q.put(None)  # None = 结束信号
    return {"reply": result["reply"], "action": result.get("action"), "actions": result.get("actions")}, result.get("thinking_steps")
