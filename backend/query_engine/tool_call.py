"""HTTP 工具调用：依次检查钩子和权限，执行，然后回填结果。"""
from dataclasses import dataclass, field
import logging
import time

from checkpoint.service import checkpoint_service
from hooks.types import HookEvent, ToolHookContext
from permissions.gate import permission_gate
from query_engine.events import ActionEvent, ToolDoneEvent, ToolErrorEvent, ToolStartEvent
from query_engine.tool_display import _extract_args_hint, _format_result_summary

logger = logging.getLogger(__name__)


@dataclass
class ToolBatch:
    steps: list
    action: dict | None
    results: list[dict] = field(default_factory=list)
    finished: bool = False

    def record(self, call_id, content, *, error=False):
        result = {"type": "tool_result", "tool_use_id": call_id, "content": content}
        if error:
            result["is_error"] = True
        self.results.append(result)

    async def execute(self, call, context, executor, hooks, attach_error_playbooks):
        name, inputs, call_id = call["name"], call.get("input") or {}, call["id"]
        hint = _extract_args_hint(name, inputs)
        yield ToolStartEvent(tool=name, input=inputs, tool_use_id=call_id)

        def hook_context(event, **extra):
            return ToolHookContext(event=event, tool_name=name, input=inputs,
                                   project_id=context.get("project_id"), ticket_id=context.get("ticket_id"),
                                   agent_type=context.get("agent_type"), **extra)

        if hooks:
            try:
                await hooks.emit(hook_context(HookEvent.PRE_TOOL_USE), blocking=True)
            except Exception as exc:
                yield ToolErrorEvent(tool=name, error=str(exc), duration_ms=0, tool_use_id=call_id)
                self.record(call_id, f"工具被拦截: {exc}", error=True)
                return
        try:
            await permission_gate.check(name, inputs, context)
        except Exception as exc:
            yield ToolErrorEvent(tool=name, error=str(exc), duration_ms=0, tool_use_id=call_id)
            self.record(call_id, f"操作被拒绝: {exc}", error=True)
            return

        started = time.monotonic()
        try:
            try:
                await checkpoint_service.maybe_capture_for_tool(name, inputs, context)
            except Exception as exc:
                logger.debug("工具快照失败 [%s]: %s", name, exc)
            text, action = await executor.execute(name, inputs, context)
            elapsed = (time.monotonic() - started) * 1000
            if isinstance(text, str) and text.startswith("工具执行失败"):
                text = await attach_error_playbooks(text, name, text, context)
            if hooks:
                await hooks.emit(hook_context(HookEvent.POST_TOOL_USE, output=text, duration_ms=elapsed))
            summary = _format_result_summary(name, text)
            self.steps.append({"tool": name, "args_hint": hint, "summary": summary, "duration_ms": round(elapsed)})
            yield ToolDoneEvent(tool=name, summary=summary, args_hint=hint, duration_ms=elapsed,
                               result=text or "", tool_use_id=call_id)
            if action:
                self.action = action
                yield ActionEvent(action_data=action)
            self.record(call_id, text)
        except Exception as exc:
            elapsed = (time.monotonic() - started) * 1000
            if hooks:
                await hooks.emit(hook_context(HookEvent.TOOL_ERROR, error=exc, duration_ms=elapsed))
            yield ToolErrorEvent(tool=name, error=str(exc), duration_ms=elapsed, tool_use_id=call_id)
            content = await attach_error_playbooks(f"Error: {exc}", name, str(exc), context)
            self.record(call_id, content, error=True)

        # 已执行的 finish（含执行失败）终结本轮；未获授权的 finish 不终结。
        self.finished = name == "finish"
