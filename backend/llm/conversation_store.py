"""保存对话、镜像摘要，并将日志发布到正确的项目或全局频道。"""
import json
import logging
from typing import Any, Dict, List, Optional

import database
import events
import session_logger
from llm.cli.adapters import _CLI_ADAPTERS
from llm.context import conversation_run
from llm.pricing import _calc_cost_usd
from llm.public_config import model_config
from utils import generate_id, iso_before, now_iso

logger = logging.getLogger("llm")


async def save_conversation(
    client, context,
    messages: List[Dict[str, str]],
    response: str,
    usage: Optional[Dict],
    duration_ms: int,
):
    """保存 LLM 会话记录到数据库"""

    is_fallback = response.startswith("[LLM_UNAVAILABLE]")
    display_model = model_config(client).display_model

    conv_id = generate_id("LLM")
    created = now_iso()
    data = {
        "id": conv_id,
        "ticket_id": context.ticket_id,
        "requirement_id": context.requirement_id,
        "project_id": context.project_id,
        "agent_type": context.agent_type,
        "action": context.action,
        "turn_id": context.turn_id,
        "dispatch_run_id": conversation_run(context),
        "messages": json.dumps(messages, ensure_ascii=False),
        "response": response,
        "model": display_model,
        "input_tokens": usage.get("input_tokens") if usage else None,
        "output_tokens": usage.get("output_tokens") if usage else None,
        "duration_ms": duration_ms,
        "cost_usd": usage.get("cost_usd") if (usage and usage.get("cost_usd")) else _calc_cost_usd(
            display_model or "",
            usage.get("input_tokens", 0) if usage else 0,
            usage.get("output_tokens", 0) if usage else 0,
        ),
        "status": "fallback" if is_fallback else "success",
        "error": None,
        "created_at": created,
        # started_at：调用开始时间 = 结束时间 - 实际耗时（落库在完成后，只能倒推）
        "started_at": iso_before(duration_ms, created),
    }
    await database.db.insert("llm_conversations", data)

    # Session Transcript 镜像（仅 tokens / duration / status，不含完整 prompt/response）
    try:
        await session_logger.session_logger.log_llm(
            requirement_id=context.requirement_id,
            agent=context.agent_type,
            action=context.action,
            ticket_id=context.ticket_id,
            model=display_model,
            input_tokens=data["input_tokens"],
            output_tokens=data["output_tokens"],
            duration_ms=data["duration_ms"],
            status=data["status"],
        )
    except Exception as e:
        logger.error("SessionLogger.log_llm 失败: %s", e)

    # === 推送到前端实时日志面板 ===

    input_t = usage.get("input_tokens", 0) if usage else 0
    output_t = usage.get("output_tokens", 0) if usage else 0
    agent_label = context.agent_type or "System"
    status_emoji = "⚠️" if is_fallback else "🤖"
    cli_note = f" via {client.cli_type}" if client.api_format == "cli" else ""
    msg = (
        f"{status_emoji} AI调用 [{display_model}{cli_note}] "
        f"{duration_ms}ms, tokens: {input_t}→{output_t}"
    )
    log_id = generate_id("LOG")
    created_at = data["created_at"]

    # CLI 模式：构造完整调用指令摘要
    cli_cmd_display = ""
    if client.api_format == "cli":
        adapter    = _CLI_ADAPTERS.get(client.cli_type, _CLI_ADAPTERS["custom"])
        cmd_prefix = client._resolve_cmd(client.cli_cmd, client.cli_type)
        raw_args   = adapter["build_cmd"](client.cli_cmd, client.cli_model, "...")
        cmd_full   = cmd_prefix + raw_args[1:]
        use_stdin  = adapter.get("stdin", False)
        if adapter.get("prompt_as_arg"):
            cli_cmd_display = " ".join(cmd_full) + " <prompt>"
        else:
            cli_cmd_display = " ".join(cmd_full) + (" < stdin" if use_stdin else "")

    detail_json = json.dumps({
        "message": msg,
        "model": display_model,
        "input_tokens": input_t,
        "output_tokens": output_t,
        "duration_ms": duration_ms,
        "llm_status": data["status"],
        **({"cli_cmd": cli_cmd_display} if cli_cmd_display else {}),
    }, ensure_ascii=False)

    log_payload = {
        "id": log_id,
        "ticket_id": context.ticket_id,
        "requirement_id": context.requirement_id,
        "agent_type": agent_label,
        "action": "llm_call",
        "from_status": None,
        "to_status": None,
        "detail": detail_json,
        "level": "info",
        "created_at": created_at,
    }

    if context.project_id:
        # 写入 ticket_logs 表（持久化）
        await database.db.insert("ticket_logs", {
            "id": log_id,
            "ticket_id": context.ticket_id,
            "subtask_id": None,
            "requirement_id": context.requirement_id,
            "project_id": context.project_id,
            "agent_type": agent_label,
            "action": "llm_call",
            "from_status": None,
            "to_status": None,
            "detail": detail_json,
            "level": "info",
            "created_at": created_at,
        })
        # 推送到项目频道
        await events.event_manager.publish_to_project(
            context.project_id, "log_added", {**log_payload, "project_id": context.project_id},
        )
    else:
        # 无项目上下文（全局 AI 助手）→ 推送到 global 频道
        await events.event_manager.publish("global", "log_added", log_payload)


async def save_tools_conversation(
    client, context,
    messages: List[Dict[str, Any]],
    input_tokens: int,
    output_tokens: int,
    duration_ms: int,
):
    """保存 chat_with_tools 的汇总调用记录（一次对话多轮合并为一条）"""
    try:
        # 只取最后一条 assistant 回复作为 response 摘要
        last_assistant = next(
            (m for m in reversed(messages) if m.get("role") == "assistant"), None
        )
        response_text = ""
        if last_assistant:
            c = last_assistant.get("content", "")
            if isinstance(c, str):
                response_text = c
            elif isinstance(c, list):
                parts = [b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text"]
                response_text = " ".join(parts)

        # 提取完整工具调用步骤（从全量 messages 中解析，不受 [-4:] 截断影响）
        _KEY_MAP = {
            "shell": "command", "grep": "pattern", "glob": "pattern",
            "read_files": "paths", "read_local_file": "path",
            "web_search": "query", "fetch_url": "url",
            "git_read_file": "path", "git_log": "branch",
            "search_knowledge": "query", "ue_call": "function",
            "list_directory": "path", "save_memory": "title",
            "Write": "path", "Edit": "path", "Read": "path",
            "write_file": "path", "edit_file": "path", "create_file": "path",
            "read_file": "path",
        }
        tools_steps = []
        tool_id_to_idx: dict = {}
        for m in messages:
            role = m.get("role")
            content = m.get("content", [])
            if role == "assistant" and isinstance(content, list):
                for blk in content:
                    if blk.get("type") == "tool_use":
                        tool_name = blk.get("name", "")
                        inp = blk.get("input", {}) or {}
                        hint_key = _KEY_MAP.get(tool_name)
                        hint_val = inp.get(hint_key, "") if hint_key else ""
                        if isinstance(hint_val, list):
                            hint_val = ", ".join(str(v) for v in hint_val[:3])
                        step = {
                            "tool": tool_name,
                            "args_hint": str(hint_val)[:150] if hint_val else "",
                            "summary": "",
                        }
                        tool_id_to_idx[blk.get("id", "")] = len(tools_steps)
                        tools_steps.append(step)
            elif role == "user" and isinstance(content, list):
                for blk in content:
                    if blk.get("type") == "tool_result":
                        tid = blk.get("tool_use_id", "")
                        res = blk.get("content", "")
                        if isinstance(res, list):
                            res = " ".join(b.get("text", "") for b in res if isinstance(b, dict))
                        idx = tool_id_to_idx.get(tid)
                        if idx is not None and idx < len(tools_steps):
                            tools_steps[idx]["summary"] = str(res)[:150]

        tools_json = json.dumps(tools_steps, ensure_ascii=False) if tools_steps else None

        created = now_iso()
        await database.db.insert("llm_conversations", {
            "id": generate_id("LLM"),
            "ticket_id": context.ticket_id,
            "requirement_id": context.requirement_id,
            "project_id": context.project_id,
            "agent_type": context.agent_type,
            "action": context.action,
            "turn_id": context.turn_id,
            "dispatch_run_id": conversation_run(context),
            "messages": json.dumps(messages[-4:], ensure_ascii=False),  # 只存最后4条节省空间
            "response": response_text[:8000],
            "model": client.model,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "duration_ms": duration_ms,
            "cost_usd": _calc_cost_usd(client.model, input_tokens, output_tokens),
            "status": "success",
            "error": None,
            "created_at": created,
            "started_at": iso_before(duration_ms, created),
            "tools_json": tools_json,
        })
    except Exception as e:
        logger.warning("[tool-use] 保存会话记录失败: %s", e)
