"""项目和全局助手共享的事件流，以及外部工具状态。"""
import asyncio
import logging
from time import monotonic
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from anyio import CancelScope
from repositories import chat_recording, projects as project_repo
from runtime_facade import registered_agents
from services.chat.assistant_turn import AssistantTurn
from services.chat.group_roles import _AGENT_CONFIG
from services.chat.message_content import _sse
from utils import generate_id

logger = logging.getLogger("chat")


@dataclass(frozen=True)
class StreamHooks:
    load_history: Callable
    save_message: Callable
    expand_files: Callable
    handle_path: Callable
    open_project: Callable
    new_h5_project: Callable
    mcp_status: Callable
    pop_card: Callable
    start_task: Callable
    finish_task: Callable
    tool_labels: Mapping


async def generate(db, hooks: StreamHooks, req, project_id: str, project=None, project_context=None):
    """项目与全局助手共用事件循环，只有项目资料、快捷动作和可见的工具字段随入口变化。"""
    registry = registered_agents()
    agent_cls = registry.get("ChatAssistant")
    if not agent_cls:
        yield _sse("error", {"message": "ChatAssistant agent 未注册"})
        return

    agent = agent_cls()
    is_project = project is not None
    sid = req.chat_session_id or "default"
    history = (await hooks.load_history(sid, project_id) if req.chat_session_id else
               [{"role": m.role, "content": m.content} for m in (req.history or [])])
    turn_id = generate_id("TURN")
    projects = []
    if not is_project:
        try:
            projects = await project_repo.brief_for_chat(db)
        except Exception:
            pass

    message, _ = await asyncio.to_thread(hooks.expand_files, req.message)
    shortcut = await hooks.handle_path(message, projects)
    if not is_project and not shortcut:
        shortcut = await hooks.open_project(message, projects) or await hooks.new_h5_project(message)
    if shortcut:
        if not is_project:
            await hooks.save_message(project_id, "user", req.message, images=req.images, session_id=sid)
        yield _sse("action", shortcut)
        yield _sse("message_done", {"full_text": "", "final_action": shortcut, "rounds": 0})
        return

    yield _sse("turn_begin", {"turn_id": turn_id})
    override = req.agent if req.agent in _AGENT_CONFIG else None
    agent_info = None
    if override:
        cfg = _AGENT_CONFIG[override]
        agent_info = {"agent": override, "emoji": cfg["emoji"], "color": cfg["color"]}
        yield _sse("agent_info", agent_info)
    if is_project and project.get("git_repo_path"):
        try:
            from mcp_client import mcp_client
            await mcp_client.warmup_project_servers(project["git_repo_path"])
        except Exception:
            pass
    async for status in hooks.mcp_status():
        yield status

    try:
        await hooks.save_message(project_id, "user", req.message, images=req.images, session_id=sid, turn_id=turn_id)
    except Exception as exc:
        logger.warning("保存用户消息失败（继续流式）: %s", exc)

    turn = AssistantTurn(project_chat=is_project)
    running_tools = {}

    async def set_status(status):
        await chat_recording.finish_turn(db, project_id, sid, status)

    async def save_reply(content, *, action=None, thinking=None, status=None):
        msg_id = None
        try:
            msg_id = await hooks.save_message(project_id, "assistant", content, action=action, thinking=thinking,
                                              session_id=sid, turn_id=turn_id)
            if status:
                await set_status(status)
        except Exception as exc:
            logger.warning("流式消息保存失败: %s", exc)
        return msg_id

    async def interrupt_turn():
        if is_project:
            await save_reply(turn.text or "（对话异常中断）", action=turn.action, thinking=turn.thinking_for_history())
        # 部分文本写失败也不能让下一轮复用中断的上下文。
        try:
            await set_status("poisoned")
        except Exception as exc:
            logger.warning("会话中断状态保存失败: %s", exc)

    try:
        kwargs = dict(user_message=message, images=req.images, history=history, session_id=sid,
                      agent_override=override, turn_id=turn_id)
        stream = (agent.chat_stream(**kwargs, project=project, project_context=project_context) if is_project
                  else agent.chat_global_stream(**kwargs, projects_brief=projects))
        async for ev in stream:
            kind = ev.get("type")
            if kind in ("error", "budget_exceeded", "message_done"):
                break
            payload = turn.consume(ev, hooks.tool_labels)
            if payload is None:
                continue
            if kind == "tool_start" and payload.get("task_id"):
                hooks.start_task(payload["task_id"], payload["label"], payload["tool"],
                              project_id=project_id if is_project else "", session_key=turn_id,
                              session_label=req.message[:30])
                running_tools[payload["task_id"]] = monotonic()
            elif kind == "tool_done" and payload.get("task_id"):
                result = ev.get("result", "")
                hooks.finish_task(payload["task_id"], result, payload["duration_ms"],
                                 payload.get("success") is not False and not (result or "").startswith("[CLI错误]"))
                running_tools.pop(payload["task_id"], None)
            yield _sse(kind, payload)
        else:
            kind = None  # 只有正常耗尽模型流才走兜底。
    except (asyncio.CancelledError, GeneratorExit):
        if is_project:
            # 请求已经取消，只允许这次收尾写完；不要继续消费模型流。
            with CancelScope(shield=True):
                await interrupt_turn()
        raise
    except Exception as exc:
        logger.error("流式聊天异常: %s", exc)
        await interrupt_turn()
        yield _sse("error", {"message": str(exc)})
        return
    finally:
        for task_id, started in running_tools.items():
            hooks.finish_task(task_id, "对话已结束，工具未返回执行结果。", (monotonic() - started) * 1000, False)

    if kind is None:
        await save_reply(turn.text or "操作已完成。", action=turn.action, thinking=turn.thinking_for_history(),
                         status="completed" if is_project else None)
        return
    if kind in ("error", "budget_exceeded"):
        detail = (ev.get("message", "未知错误") if kind == "error"
                  else f"已达到对话限制：{ev.get('reason', '预算超限')}")
        await save_reply(f"⚠️ {detail}", status="error" if is_project else None)
        yield _sse("error", {"message": detail})
        return

    picked = ev.get("action")
    if not is_project and not picked:
        picked = hooks.pop_card(sid)
    emit_action = not is_project and picked and not turn.action
    turn.action = turn.action or picked or ({"type": "group_agent_reply", **agent_info} if agent_info else None)
    repo_root = (project or {}).get("local_repo_path") or (project or {}).get("git_repo_path") or ""
    suffix = turn.files_suffix(repo_root)
    msg_id = await save_reply((turn.text or "操作已完成。") + suffix, action=turn.action,
                              thinking=turn.thinking_for_history(ev.get("thinking_steps")), status="completed")
    if emit_action:
        yield _sse("action", picked)
    if suffix:
        yield _sse("text_delta", {"delta": suffix})
    yield _sse("message_done", {"rounds": ev.get("rounds", 1), "stop_reason": ev.get("stop_reason", "end_turn"),
                                "msg_id": msg_id, "turn_id": turn_id, "total_tokens": ev.get("total_tokens", 0)})


async def mcp_status_events():
    """检查 MCP server 连接状态，若有 server 正在启动则推进度事件并等待（最多 5s）。

    无 warming_up server 时立即返回（零开销）。
    """
    try:
        from mcp_client import mcp_client

        def _snapshot():
            return {
                "connecting": sorted(mcp_client._warming_up),
                "ready": sorted(n for n, c in mcp_client._servers.items() if c.status == "running"),
                "failed": sorted(n for n, c in mcp_client._servers.items()
                                 if c.status not in ("running", "starting") and n not in mcp_client._warming_up),
            }

        snap = _snapshot()
        if not snap["connecting"] and not snap["ready"] and not snap["failed"]:
            return  # 没有任何 MCP server，直接跳过

        # 至少有一个 server（不管状态），推一次初始状态
        yield _sse("mcp_status", snap)

        # 有 server 正在启动时，轮询等待（最多 5s）
        _deadline = asyncio.get_event_loop().time() + 5.0
        while snap["connecting"] and asyncio.get_event_loop().time() < _deadline:
            await asyncio.sleep(0.4)
            new_snap = _snapshot()
            if new_snap != snap:
                snap = new_snap
                yield _sse("mcp_status", snap)

    except Exception:
        pass  # MCP 不可用时静默跳过
