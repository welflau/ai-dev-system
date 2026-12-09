"""CLI 一轮查询：回放供应商事件、维护工具时间轴、提交预算及最终回复。"""
from contextlib import aclosing
from dataclasses import dataclass, field
import json
import logging
import re
import time

from checkpoint.service import checkpoint_service
from query_engine.events import (
    ActionEvent, BudgetExceededEvent, CliResumeFailedEvent, CliSessionIdEvent, MessageDoneEvent,
    TextDeltaEvent, ThinkingDeltaEvent, ThinkingDoneEvent, ToolDoneEvent, ToolErrorEvent, ToolStartEvent,
)
from query_engine.tool_display import _extract_args_hint, _format_result_summary, _synthesize_confirm_action

logger = logging.getLogger("query_engine.engine")


@dataclass
class CliRound:
    steps: list
    confirmations: list
    action: dict | None
    text: str = ""
    display: str = ""
    timed_out: bool = False
    timeout: float = 0
    reason: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    times: dict = field(default_factory=dict)
    names: dict = field(default_factory=dict)
    inputs: dict = field(default_factory=dict)
    started: set = field(default_factory=set)

    async def receive(self, ev, context):
        etype = ev.get("type", "")
        if etype == "text_delta":
            chunk = ev.get("delta", "")
            self.text += chunk
            yield TextDeltaEvent(delta=chunk)
        elif etype == "thinking_delta":
            yield ThinkingDeltaEvent(delta=ev.get("delta", ""))
        elif etype == "cli_session_id":
            # Session Resume: 上抛给 chat_assistant 存 DB
            yield CliSessionIdEvent(session_id=ev.get("session_id", ""))
        elif etype == "cli_resume_failed":
            # Session 已过期：上抛给 chat_assistant 清除旧 session_id 并重试
            yield CliResumeFailedEvent(old_session_id=ev.get("old_session_id", ""))
            return
        elif etype == "cli_timeout":
            # CLI 超时 ≠ 正常结束。产物可能已写完（MCP 工具调用成功），
            # 但这一轮没走完，不能当 success —— 上抛预算超限。
            # reason=aborted：用户点了停止，同样不能当 success。
            self.timed_out = True
            self.timeout = float(ev.get("timeout") or 0)
            self.reason = ev.get("reason") or ""
        elif etype == "cli_tool_start":
            tid = ev["tool_use_id"]
            if tid not in self.started:
                self.started.add(tid)
                self.times[tid] = time.monotonic()
                self.names[tid] = ev["name"]
                self.inputs[tid] = ev.get("input", {}) or {}
                # CLI Write/Edit：尽力拍快照（tool_start 时写入可能已发生）
                try:
                    await checkpoint_service.maybe_capture_for_tool(
                        ev["name"], self.inputs[tid], context,
                    )
                except Exception as exc:
                    logger.debug("CLI 工具快照失败 [%s]: %s", ev["name"], exc)
                yield ToolStartEvent(
                    tool=ev["name"],
                    input=self.inputs[tid],
                    tool_use_id=tid,
                )
        elif etype == "cli_tool_result":
            tid = ev["tool_use_id"]
            elapsed = (time.monotonic() - self.times.pop(tid, time.monotonic())) * 1000
            tool_name = self.names.pop(tid, tid)
            tool_input = self.inputs.pop(tid, {}) or {}
            args_hint = _extract_args_hint(tool_name, tool_input)
            result_text = ev.get("result", "") or ""
            summary = _format_result_summary(tool_name, result_text) if result_text else ""
            if ev.get("success") is False:
                self.steps.append({"tool": tool_name, "args_hint": args_hint, "summary": summary,
                                   "duration_ms": round(elapsed), "success": False})
                yield ToolErrorEvent(tool=tool_name, error=result_text, duration_ms=elapsed, tool_use_id=tid)
                return
            self.steps.append({
                "tool": tool_name,
                "args_hint": args_hint,
                "summary": summary,
                "duration_ms": round(elapsed),
            })
            yield ToolDoneEvent(
                tool=tool_name,
                summary=summary,
                args_hint=args_hint,
                duration_ms=elapsed,
                result=result_text,
                tool_use_id=tid,
            )
            # CLI 直调 MCP confirm_*：项目 SSE 可能无人订阅，流式 ActionEvent 作主路径
            _synth = _synthesize_confirm_action(tool_name, tool_input, result_text)
            if _synth:
                self.action = _synth
                self.confirmations.append(_synth)
                logger.info(
                    "CLI confirm 合成 ActionEvent: %s %s",
                    _synth.get("type"),
                    (_synth.get("title") or _synth.get("name") or "")[:40],
                )
                yield ActionEvent(action_data=_synth)
        elif etype == "stop":
            # CLI result 行里取到的真实 token 数（_normalize_cli_usage 解析）。
            # 以前这里直接 break，usage 是空 dict，budget.consume() 从没
            # 被调用过，预算的 token 维度对默认模型等于不存在。
            _cli_stop_usage = ev.get("usage", {})
            self.input_tokens  = _cli_stop_usage.get("input_tokens",  0) or 0
            self.output_tokens = _cli_stop_usage.get("output_tokens", 0) or 0
            return


_ACTION_BLOCK = re.compile(r'\[ACTION:(\w+)\]([\s\S]*?)\[/ACTION\]')


def _action_params(body):
    try:
        decoded = json.loads(body)
    except ValueError:
        params = {}
        for line in body.splitlines():
            key, colon, value = line.partition(':')
            key, value = key.strip(), value.strip()
            if key and colon:
                params[key] = [part.strip() for part in value.split(',') if part.strip()] if key == "traits" else value
        return params
    return decoded if isinstance(decoded, dict) else {}


def _result_message(result):
    text = (result or "").strip()
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except ValueError:
            data = {}
        if isinstance(data, dict):
            message = data.get("message") or data.get("error")
            if message:
                return message
    return text[:500]


async def _text_action(state, engine, context):
    match = _ACTION_BLOCK.search(state.text)
    if not match:
        state.display = state.text
        return

    kind = match.group(1)
    tool = kind.lower()
    params = _action_params(match.group(2).strip())
    clean = _ACTION_BLOCK.sub("", state.text).strip()
    action = None
    tool_use_id = f"action-{tool}"
    try:
        yield ToolStartEvent(tool=tool, input=params, tool_use_id=tool_use_id)
        started = time.monotonic()
        result, card = await engine.executor.execute(tool, params, context or {})
        elapsed = (time.monotonic() - started) * 1000
        hint = _extract_args_hint(tool, params)
        summary = _format_result_summary(tool, result or "")
        state.steps.append({"tool": tool, "args_hint": hint, "summary": summary, "duration_ms": round(elapsed)})
        yield ToolDoneEvent(tool=tool, summary=summary, args_hint=hint, duration_ms=elapsed,
                            result=result or "", tool_use_id=tool_use_id)
        if card and isinstance(card, dict):
            action = card
        elif message := _result_message(result):
            clean = (clean + "\n\n" if clean else "") + message
    except Exception as exc:
        logger.warning("CLI ACTION 执行失败 [%s]: %s", tool, exc)
        action = {"type": kind, **params}
        clean = (clean + "\n\n" if clean else "") + f"执行 {tool} 失败: {exc}"

    if action:
        state.action = action
        yield ActionEvent(action_data=action)
    state.display = clean or ("" if state.action else state.text)


async def run_cli_round(engine, messages, system, context, thinking_steps, final_action, confirmations):
    remaining = engine.budget.max_seconds - engine.budget.elapsed_seconds
    if remaining <= 0:
        await engine._emit_session_end(context, 0, "budget_exceeded")
        yield BudgetExceededEvent(reason=f"时间上限已达到（{engine.budget.max_seconds:g}s）")
        return
    state = CliRound(thinking_steps, confirmations, final_action)
    read = getattr(engine.llm, "stream_cli_round", None) or engine.llm._call_cli_stream
    stream = read(
        ([{"role":"system","content":system}] + messages) if system else messages,
        temperature=0.7, max_tokens=4000, resume_session_id=engine.resume_session_id,
        timeout_override=remaining,
    )
    async with aclosing(stream):
        async for ev in stream:
            async with aclosing(state.receive(ev, context)) as outputs:
                async for output in outputs:
                    yield output
            if ev.get("type") == "cli_resume_failed":
                return
            if ev.get("type") == "stop":
                break
    if state.timed_out:
        await engine._emit_session_end(context, 1, "budget_exceeded")
        reason = "工单已停止" if state.reason == "aborted" else f"CLI 调用超时（{state.timeout:.0f}s）"
        yield BudgetExceededEvent(reason=reason)
        return
    if state.text:
        yield ThinkingDoneEvent(text="")
    async with aclosing(_text_action(state, engine, context)) as outputs:
        async for output in outputs:
            yield output
    engine.budget.consume(tokens=state.input_tokens + state.output_tokens, turns=1)
    await engine._emit_session_end(context, 1, "done")
    yield MessageDoneEvent(full_text=state.display, thinking_steps=state.steps, final_action=state.action,
                           all_confirm_results=list(state.confirmations), rounds=1, total_tokens=engine.budget.used_tokens)
