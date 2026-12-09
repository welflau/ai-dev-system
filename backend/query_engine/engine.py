"""
QueryEngine — 统一的 LLM 工具调用循环引擎。

职责：
  - 管理"LLM → tool_use → 执行 → 回填"循环
  - 执行预算检查（Token / 轮次 / 时间）
  - 在每次工具执行前后触发 Pre/Post Hooks
  - 规范化消息格式
  - 以标准事件流 (QueryEvent) 对外输出

不负责：
  - HTTP 层（由 api/chat.py 处理）
  - 消息持久化（由调用方决定）
  - Agent 系统提示（由 Agent 自己构建）
  - 工具内部实现（通过 ToolExecutorProtocol 注入）
"""
from llm.calls import QueryModel
from llm.public_config import model_config
import logging
from typing import Any, AsyncIterator, Dict, List, Optional

from knowledge_search import SKIP_ERROR_LOOKUP_TOOLS, format_playbooks_for_llm, lookup_error_playbook
from contextlib import aclosing
from hooks.types import HookEvent, ToolHookContext
from query_engine.cli_round import run_cli_round
from query_engine.http_round import HttpRound
from query_engine.tool_call import ToolBatch
from query_engine.tool_display import (
    _extract_args_hint, _paths_from_tool_input, _format_result_summary, _synthesize_confirm_action,
)
from query_engine.budget import Budget
from query_engine.events import (
    BudgetExceededEvent,
    ErrorEvent,
    MessageDoneEvent,
    RoundStartEvent,
    TextDeltaEvent,
)
from query_engine.executor import ToolExecutorProtocol

logger = logging.getLogger("query_engine.engine")


async def _attach_error_playbooks(
    content: str,
    tool_name: str,
    error_text: str,
    context: Optional[Dict[str, Any]],
) -> str:
    """工具报错后自动检索知识库，把手册拼进下一轮 LLM 的 tool_result。"""
    short = (tool_name or "").rsplit("__", 1)[-1]
    if short in SKIP_ERROR_LOOKUP_TOOLS:
        return content
    try:
        hits = await lookup_error_playbook(
            error_text or "",
            (context or {}).get("project_id"),
            tool_name=tool_name or "",
        )
        block = format_playbooks_for_llm(hits)
        if block:
            return f"{content}\n\n{block}"
    except Exception as e:
        logger.debug("报错知识库检索失败（忽略）: %s", e)
    return content

class QueryEngine:
    """
    统一的 LLM 工具调用循环引擎。

    用法：
        engine = QueryEngine(llm_client, executor, budget, hooks)
        async for event in engine.run(messages, system, tools, context):
            if isinstance(event, TextDeltaEvent): ...
    """

    def __init__(
        self,
        llm_client: QueryModel,
        tool_executor: ToolExecutorProtocol,
        budget: Optional[Budget] = None,
        hooks=None,        # HookRegistry | None
        max_rounds: int = 10,
        enable_thinking: bool = False,   # J-3 Extended Thinking
        thinking_budget: int = 8000,     # API 要求 >= 1024
        resume_session_id: str = "",     # Session Resume: CLI --resume 参数
    ):
        self.llm = llm_client
        self.executor = tool_executor
        self.budget = budget or Budget()
        self.hooks = hooks
        self.max_rounds = max_rounds
        self.enable_thinking = enable_thinking
        self.thinking_budget = max(thinking_budget, 1024)
        self.resume_session_id = resume_session_id

    async def run(
        self,
        messages: List[Dict[str, Any]],
        system: str,
        tools: List[Dict[str, Any]],
        context: Dict[str, Any],
    ) -> AsyncIterator:
        """
        主循环。每个循环节点：
          1. 预算检查
          2. 流式 LLM 调用
          3. 消耗预算
          4. 无工具调用 → 结束
          5. 执行每个工具（带 Pre/Post Hooks）
          6. 回填 tool_result → 进入下一轮
        """
        if not self.llm.is_configured:
            yield TextDeltaEvent(delta="[LLM 未配置，无法回复]")
            yield MessageDoneEvent(
                full_text="[LLM 未配置，无法回复]",
                thinking_steps=[], final_action=None, rounds=0, total_tokens=0,
            )
            return

        await self._emit_prompt_submit(messages, context)

        current_messages = list(messages)
        full_text = ""
        thinking_steps = []
        final_action = None
        all_confirm_results = []
        round_count = 0

        for round_no in range(self.max_rounds):
            # J-3b: 通知前端新一轮开始（用于分组展示）
            yield RoundStartEvent(round=round_no + 1)

            # ── 1. 预算检查 ────────────────────────────────────────────
            if reason := self.budget.check():
                logger.warning("QueryEngine 预算超限（轮 %d）: %s", round_no, reason)
                # 超限也要 emit SESSION_END：否则 tool_audit_log 里这一轮
                # 干脆没有 query_engine:done 记录，事后看只剩「对话突然断了」，
                # 恰好把最该留痕的一类结束方式漏掉了。
                await self._emit_session_end(context, round_count, "budget_exceeded")
                yield BudgetExceededEvent(reason=reason)
                return

            # ── 2. 流式 LLM 调用 ──────────────────────────────────────
            # CLI 模式：使用 _call_cli_stream 实现真正的流式输出
            if model_config(self.llm).api_format == "cli":
                async with aclosing(run_cli_round(self, current_messages, system, context, thinking_steps,
                                                  final_action, all_confirm_results)) as stream:
                    async for event in stream:
                        yield event
                return

            response = HttpRound()
            async with aclosing(response.read(self.llm, current_messages, tools, system,
                                              enable_thinking=self.enable_thinking,
                                              thinking_budget=self.thinking_budget)) as stream:
                async for event in stream:
                    yield event
                    if isinstance(event, ErrorEvent):
                        return
            full_text += "".join(response.text)
            self.budget.consume(tokens=response.tokens, turns=1)
            round_count += 1

            # ── 4. 无工具调用 → 对话结束 ──────────────────────────────
            if not response.calls:
                # 同步 executor 里可能有的额外 thinking_steps / action
                if hasattr(self.executor, 'thinking_steps'):
                    thinking_steps = self.executor.thinking_steps or thinking_steps
                if hasattr(self.executor, 'primary_action_result') and self.executor.primary_action_result:
                    final_action = self.executor.primary_action_result
                if hasattr(self.executor, 'all_confirm_results'):
                    all_confirm_results = self.executor.all_confirm_results

                await self._emit_session_end(context, round_count, "done")
                await self._emit_assistant_stop(context, full_text, round_count)
                yield MessageDoneEvent(
                    full_text=full_text,
                    thinking_steps=thinking_steps,
                    final_action=final_action,
                    rounds=round_count,
                    total_tokens=self.budget.used_tokens,
                    all_confirm_results=all_confirm_results,
                    stop_reason=response.stop_reason,
                )
                return

            current_messages.append(response.history_entry())
            batch = ToolBatch(thinking_steps, final_action)
            for call in response.calls:
                async with aclosing(batch.execute(call, context, self.executor, self.hooks,
                                                  _attach_error_playbooks)) as outputs:
                    async for event in outputs:
                        yield event
                if batch.finished:
                    break
            current_messages.append({"role": "user", "content": batch.results})
            final_action = batch.action
            if batch.finished:
                await self._emit_session_end(context, round_count, "finish")
                yield MessageDoneEvent(
                    full_text=full_text, thinking_steps=thinking_steps, final_action=final_action,
                    rounds=round_count, total_tokens=self.budget.used_tokens, all_confirm_results=all_confirm_results,
                )
                return

        # 达到最大轮数
        logger.warning("QueryEngine 达到最大轮数 %d", self.max_rounds)
        await self._emit_session_end(context, round_count, "max_rounds")
        yield MessageDoneEvent(
            full_text=full_text,
            thinking_steps=thinking_steps,
            final_action=final_action,
            rounds=round_count,
            total_tokens=self.budget.used_tokens,
            all_confirm_results=all_confirm_results,
        )

    async def _emit_prompt_submit(self, messages, context):
        if not self.hooks:
            return
        try:
            last = next((m.get("content", "") for m in reversed(messages) if m.get("role") == "user"), "")
            if isinstance(last, list):
                last = " ".join(b.get("text", "") for b in last if isinstance(b, dict))
            await self.hooks.emit(ToolHookContext(
                event=HookEvent.USER_PROMPT_SUBMIT, user_message=str(last)[:500],
                project_id=context.get("project_id"), agent_type=context.get("agent_type"),
            ))
        except Exception as exc:
            logger.debug("USER_PROMPT_SUBMIT 通知失败: %s", exc)

    async def _emit_assistant_stop(self, context: dict, full_text: str, rounds: int) -> None:
        """AI 回复完成后 emit ASSISTANT_STOP Hook，用于注入 nudge 消息等后处理"""
        if not self.hooks:
            return
        try:
            await self.hooks.emit(ToolHookContext(
                event=HookEvent.ASSISTANT_STOP,
                assistant_reply=full_text[:300] if full_text else "",
                rounds=rounds,
                project_id=context.get("project_id"),
                agent_type=context.get("agent_type"),
            ))
        except Exception as e:
            logger.debug("_emit_assistant_stop 失败（非致命）: %s", e)

    async def _emit_session_end(self, context: dict, rounds: int, reason: str) -> None:
        """在 MessageDone 前 emit SESSION_END Hook，用于审计日志记录本次 QueryEngine 运行统计"""
        if not self.hooks:
            return
        try:
            ctx = ToolHookContext(
                event=HookEvent.SESSION_END,
                tool_name="query_engine",
                input={
                    "rounds":       rounds,
                    "total_tokens": self.budget.used_tokens,
                    "elapsed_s":    round(self.budget.elapsed_seconds, 1),
                    "reason":       reason,          # done / max_rounds
                    "max_tokens":   self.budget.max_tokens,
                    "max_turns":    self.budget.max_turns,
                },
                duration_ms=self.budget.elapsed_seconds * 1000,
                project_id=context.get("project_id"),
                ticket_id=context.get("ticket_id"),
                agent_type=context.get("agent_type"),
            )
            await self.hooks.emit(ctx)
        except Exception as e:
            logger.debug("_emit_session_end 失败（非致命）: %s", e)
