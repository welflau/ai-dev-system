"""项目与全局助手共用的事件协议；失效 CLI 会话最多重新尝试一次。"""
from contextlib import aclosing

from query_engine.events import (
    ActionEvent, BudgetExceededEvent, CliResumeFailedEvent, CliSessionIdEvent, ErrorEvent,
    MessageDoneEvent, RoundStartEvent, TextDeltaEvent, ThinkingDeltaEvent, ThinkingDoneEvent,
    ToolDoneEvent, ToolErrorEvent, ToolStartEvent,
)
from repositories import chat_resume


def payload(event):
    if isinstance(event, TextDeltaEvent):
        return {"type":"text_delta", "delta":event.delta}
    if isinstance(event, RoundStartEvent):
        return {"type":"round_start", "round":event.round}
    if isinstance(event, ThinkingDeltaEvent):
        return {"type":"thinking_delta", "delta":event.delta}
    if isinstance(event, ThinkingDoneEvent):
        return {"type":"thinking_done", "text":event.text}
    if isinstance(event, ToolStartEvent):
        return {"type":"tool_start", "tool":event.tool, "tool_use_id":event.tool_use_id, "input":event.input}
    if isinstance(event, ToolDoneEvent):
        return {"type":"tool_done", "tool":event.tool, "summary":event.summary, "args_hint":event.args_hint,
                "duration_ms":round(event.duration_ms), "result":event.result,
                **({"tool_use_id":event.tool_use_id} if event.tool_use_id else {})}
    if isinstance(event, ToolErrorEvent):
        return {"type":"tool_done", "tool":event.tool, "summary":f"错误: {event.error}", "args_hint":"",
                "duration_ms":round(event.duration_ms), "result":event.error, "success":False,
                **({"tool_use_id":event.tool_use_id} if event.tool_use_id else {})}
    if isinstance(event, ActionEvent):
        return {"type":"action", "payload":event.action_data}
    if isinstance(event, MessageDoneEvent):
        return {"type":"message_done", "rounds":event.rounds, "thinking_steps":event.thinking_steps or [],
                "action":event.final_action, "actions":event.all_confirm_results if len(event.all_confirm_results)>1 else None,
                "stop_reason":event.stop_reason, "total_tokens":event.total_tokens}
    if isinstance(event, BudgetExceededEvent):
        return {"type":"budget_exceeded", "reason":event.reason}
    if isinstance(event, ErrorEvent):
        return {"type":"error", "message":event.message}


async def stream_events(make_engine, args, *, store, session_id, resume_id, project=None, executor=None, review=None):
    owner = project.get("id") if project else None
    expected = resume_id
    for attempt in range(2):
        engine = make_engine(resume_session_id=resume_id if not attempt else "")
        async with aclosing(engine.run(*args)) as stream:
            async for event in stream:
                if isinstance(event, CliResumeFailedEvent):
                    if attempt or not resume_id:
                        yield {"type":"error", "message":"CLI 会话恢复失败，无法继续本轮对话。"}
                        return
                    if await chat_resume.replace(store, owner, session_id, resume_id, ""):
                        expected = ""
                    break
                if isinstance(event, CliSessionIdEvent):
                    if event.session_id and await chat_resume.replace(store, owner, session_id, expected, event.session_id):
                        expected = event.session_id
                    continue
                if isinstance(event, MessageDoneEvent) and project and project.get("mode") == "manual":
                    changes = executor.changed_files if executor else []
                    if changes:
                        paths = "\n".join(f"  - `{path}`" for path in changes)
                        yield {"type":"text_delta", "delta":f"\n\n---\n📝 **本次共修改 {len(changes)} 个文件：**\n{paths}\n\n请自行决定提交时机（git commit / p4 submit）。"}
                data = payload(event)
                if data is not None:
                    yield data
                if isinstance(event, ToolDoneEvent) and project and review and event.result and event.tool in {"write_file","edit_file","Write","Edit"}:
                    feedback = await review(event, project)
                    if feedback:
                        yield feedback
            else:
                return
