"""普通对话、JSON 回复、工具循环和连接探测的共同实现。"""
import asyncio as _asyncio
from llm.json_values import extract_json_value
import shutil
import json
import logging
import time
from copy import copy
from contextlib import aclosing
from typing import Any, AsyncGenerator, Dict, List, Optional

from llm.cli.adapters import CliCommandMixin, cli_command_error
from llm.cli.runner import create_background_process, kill_process_tree
from llm.cli.invocation import CliInvocationMixin
from llm.context import _truncate, context_label
from llm.conversation_store import save_conversation, save_tools_conversation
from llm.providers.anthropic import AnthropicProviderMixin
from llm.providers.openai import OpenAIProviderMixin
from llm.public_config import ModelConfig, model_config

logger = logging.getLogger("llm")


class ChatClient(CliInvocationMixin, CliCommandMixin, AnthropicProviderMixin, OpenAIProviderMixin):
    """客户端的公共行为；宿主提供本轮上下文和工单进程服务。"""

    async def chat_with_model(self, model, messages, temperature, max_tokens):
        """单次指定模型不写共享配置；并发请求各用自己的模型。"""
        request = copy(self)
        request.model = request.cli_model = model
        request._pending_requests = 0
        self._pending_requests += 1
        try:
            return await request._chat(messages, temperature, max_tokens)
        finally:
            self._pending_requests -= 1

    def __init__(self, config: Optional[Dict[str, Any]], *, defaults):
        """config 非空 = 用给定配置覆盖全局 settings（per-agent 客户端用）；
        空 = 全局默认（llm_client 单例）。空字符串/None 字段回退 settings。"""
        cfg = config or {}

        def gv(key: str, default):
            v = cfg.get(key)
            return default if v in (None, "") else v

        self.base_url = gv("base_url", defaults.LLM_BASE_URL).rstrip("/")
        self.api_key = gv("api_key", defaults.LLM_API_KEY)
        self.model = gv("model", defaults.LLM_MODEL)
        self.timeout = int(cfg.get("timeout") or defaults.LLM_TIMEOUT)
        self.max_retries = int(cfg.get("max_retries") or defaults.LLM_MAX_RETRIES)
        self.api_format = gv("api_format", defaults.LLM_API_FORMAT)  # "anthropic" / "openai" / "cli"
        self._pending_requests: int = 0   # 当前在途 LLM 请求数（供 /api/metrics 读取）

        # CLI 模式专属
        self.cli_type    = gv("cli_type", defaults.LLM_CLI_TYPE)
        if self.cli_type == "agy":
            inherit = defaults.LLM_CLI_TYPE == "agy"
            self.cli_cmd = gv("cli_cmd", defaults.LLM_CLI_CMD if inherit else "") or "agy"
            self.cli_model = cfg.get("cli_model", defaults.LLM_CLI_MODEL if inherit else "") or ""
        else:
            self.cli_cmd = gv("cli_cmd", defaults.LLM_CLI_CMD)
            self.cli_model = gv("cli_model", defaults.LLM_CLI_MODEL) or self.model
        self.cli_timeout = int(cfg.get("cli_timeout") or defaults.LLM_CLI_TIMEOUT)

    @property
    def config_snapshot(self) -> ModelConfig:
        return model_config(self)

    @property
    def is_configured(self) -> bool:
        """是否已配置 LLM"""
        if self.api_format == "cli":
            return bool(self.cli_cmd and not cli_command_error(self.cli_type, self.cli_cmd))
        return bool(self.base_url and self.api_key)

    async def _chat(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.7,
        max_tokens: int = 4096,
    ) -> str:
        """异步聊天补全（自动根据 api_format 选择后端）+ 自动记录会话"""
        ctx = context_label(self._context)

        if not self.is_configured:
            logger.warning("[%s] LLM 未配置，降级处理", ctx)
            response_text = self._fallback_response(messages)
            try:
                await self._save_conversation(messages, response_text, None, 0)
            except Exception as e:
                logger.error("[%s] 保存降级会话记录失败: %s", ctx, e)
            return response_text

        # 提取 prompt 摘要用于日志
        prompt_summary = ""
        for msg in messages:
            if msg["role"] == "user":
                prompt_summary = _truncate(msg["content"], 150)
                break

        logger.info(
            "🚀 [%s] LLM 请求 → %s (model=%s, temp=%.1f, max_tokens=%d)",
            ctx, self.api_format, self.model, temperature, max_tokens,
        )
        logger.info("   📝 Prompt: %s", prompt_summary)

        start_time = time.time()
        self._pending_requests += 1
        try:
            if self.api_format == "anthropic":
                response_text, usage = await self._call_anthropic(messages, temperature, max_tokens)
            elif self.api_format == "cli":
                # 工单上下文：走流式 CLI，实时推 ticket_llm_token（前端「思考中」面板）
                # 无工单时保持原非流式路径（后台脚本/短调用）
                if self._context.ticket_id and self._context.project_id:
                    response_text, usage = await self._call_cli_via_stream(
                        messages, temperature, max_tokens
                    )
                else:
                    response_text, usage = await self._call_cli(messages, temperature, max_tokens)
            else:
                response_text, usage = await self._call_openai(messages, temperature, max_tokens)
        finally:
            self._pending_requests -= 1

        duration_ms = int((time.time() - start_time) * 1000)

        # 判断是否降级
        is_fallback = response_text.startswith("[LLM_UNAVAILABLE]")

        if is_fallback:
            logger.warning(
                "⚠️  [%s] LLM 降级响应 (%dms)",
                ctx, duration_ms,
            )
        else:
            input_t = usage.get("input_tokens", "?") if usage else "?"
            output_t = usage.get("output_tokens", "?") if usage else "?"
            logger.info(
                "✅ [%s] LLM 响应 OK (%dms) tokens: %s→%s | 响应: %s",
                ctx, duration_ms, input_t, output_t,
                _truncate(response_text, 120),
            )

        # 异步记录 LLM 会话（不阻塞主流程）
        try:
            await self._save_conversation(messages, response_text, usage, duration_ms)
        except Exception as e:
            logger.error("[%s] 保存会话记录失败: %s", ctx, e)

        return response_text

    async def _save_conversation(
        self,
        messages: List[Dict[str, str]],
        response: str,
        usage: Optional[Dict],
        duration_ms: int,
    ):
        return await save_conversation(self, self._context, messages, response, usage, duration_ms)

    async def _save_tools_conversation(
        self,
        messages: List[Dict[str, Any]],
        input_tokens: int,
        output_tokens: int,
        duration_ms: int,
    ):
        return await save_tools_conversation(self, self._context, messages, input_tokens, output_tokens, duration_ms)

    _extract_json_value = staticmethod(extract_json_value)

    async def generate(self, prompt: str, **kwargs) -> str:
        """简便方法：单次生成"""
        messages = [{"role": "user", "content": prompt}]
        return await self.chat(messages, **kwargs)

    async def _chat_json(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.3,
        max_tokens: int = 16000,
    ) -> Any:
        """聊天并解析 JSON 响应"""
        ctx = context_label(self._context)

        # 添加 JSON 格式要求
        system_msg = {
            "role": "system",
            "content": "请以纯 JSON 格式回复，不要包含 markdown 代码块标记。",
        }
        all_messages = [system_msg] + messages

        response = await self._chat(all_messages, temperature=temperature, max_tokens=max_tokens)

        # 清洗并解析 JSON
        cleaned = response.strip()
        if cleaned.startswith("```"):
            # 去掉 markdown 代码块
            lines = cleaned.split("\n")
            lines = [l for l in lines if not l.strip().startswith("```")]
            cleaned = "\n".join(lines)

        try:
            result = json.loads(cleaned)
            logger.info("   📦 [%s] JSON 解析成功 (keys: %s)", ctx,
                        list(result.keys()) if isinstance(result, dict) else f"list[{len(result)}]")
            return result
        except json.JSONDecodeError:
            result, pos = self._extract_json_value(cleaned)
            if result is not None:
                logger.info("   📦 [%s] JSON 二次解析成功 (从位置 %d 提取, keys: %s)", ctx, pos,
                            list(result.keys()) if isinstance(result, dict) else f"list[{len(result)}]")
                return result
            logger.error("   ❌ [%s] JSON 解析失败! 原始响应: %s", ctx, _truncate(cleaned, 300))
            return None

    async def _chat_with_tools(
        self,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
        tool_executor,          # SkillExecutor 实例，需实现 async execute(name, input) -> str
        max_rounds: int = 10,
        temperature: float = 0.3,
        max_tokens: int = 16000,
        system: str = "",
    ) -> Dict[str, Any]:
        """
        带工具的 ReAct 循环。
        - tools: Anthropic 格式的 tool schema 列表
        - tool_executor: 实现 execute(tool_name, tool_input) -> str 的对象
        - 返回 {"messages": [...], "rounds": n, "finished": bool}
        """
        ctx = context_label(self._context)

        if not self.is_configured:
            logger.warning("[%s] LLM 未配置，跳过 tool use", ctx)
            return {"messages": messages, "rounds": 0, "finished": False}

        # CLI 模式：tools 由 MCP server 提供，不需要文本协议注入
        if self.api_format == "cli":
            logger.info("[%s] CLI 模式降级（tools 由 MCP 提供）", ctx)
            if system:
                all_messages = [{"role": "system", "content": system}] + list(messages)
            else:
                all_messages = list(messages)
            response = await self._chat(all_messages, temperature=temperature, max_tokens=max_tokens)
            final_messages = list(messages) + [{"role": "assistant", "content": response}]
            return {"messages": final_messages, "rounds": 1, "finished": True, "cli_fallback": True}

        history = list(messages)  # 不修改原始列表
        _total_input_tokens = 0
        _total_output_tokens = 0
        _t0 = time.time()

        for round_no in range(max_rounds):
            logger.info("🔄 [%s] Tool-use 第 %d 轮", ctx, round_no + 1)

            if self.api_format == "anthropic":
                response = await self._call_anthropic_tools(
                    history, tools, system, temperature, max_tokens
                )
            else:
                response = await self._call_openai_tools(
                    history, tools, system, temperature, max_tokens
                )

            if response is None:
                logger.error("[%s] Tool-use 第 %d 轮 LLM 调用失败", ctx, round_no + 1)
                break

            # 累计 token 消耗
            _usage = response.get("usage", {})
            _total_input_tokens  += _usage.get("input_tokens", 0) or 0
            _total_output_tokens += _usage.get("output_tokens", 0) or 0

            stop_reason = response.get("stop_reason") or response.get("finish_reason", "")
            content = response.get("content", [])

            # Sanitize：LLM 偶尔在 tool_use block 里给出 input=[] 而非 {}，
            # 原样塞回 history 会让下一轮 Anthropic 返回 400（schema 要求 object）。
            # 在追加历史前兜底修正。
            for b in content:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    if not isinstance(b.get("input"), dict):
                        logger.warning(
                            "[%s] tool_use.input 非 dict（%s），归一化为 {}",
                            ctx, type(b.get("input")).__name__,
                        )
                        b["input"] = {}

            # 把本轮 assistant 回复加入历史
            history.append({"role": "assistant", "content": content})

            # 检查是否需要调用工具
            tool_calls = [b for b in content if isinstance(b, dict) and b.get("type") == "tool_use"]
            if not tool_calls:
                # 没有 tool_use block —— 模型直接给出最终回复
                logger.info("✅ [%s] Tool-use 完成（无工具调用），%d 轮", ctx, round_no + 1)
                await self._save_tools_conversation(history, _total_input_tokens, _total_output_tokens, int((time.time()-_t0)*1000))
                return {"messages": history, "rounds": round_no + 1, "finished": True}

            # 执行所有工具调用，收集结果
            tool_results = []
            should_finish = False
            for block in tool_calls:
                tool_name = block.get("name", "")
                tool_input = block.get("input", {})
                tool_use_id = block.get("id", f"tu_{round_no}")

                logger.info("🔧 [%s] 调用工具: %s, 参数: %s", ctx, tool_name,
                            str(tool_input)[:200])

                result_text = await tool_executor.execute(tool_name, tool_input)
                logger.info("   └─ 结果: %s", result_text[:200])

                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": tool_use_id,
                    "content": result_text,
                })

                if tool_name == "finish":
                    should_finish = True

            # 工具结果作为 user 消息追加
            history.append({"role": "user", "content": tool_results})

            if should_finish:
                logger.info("✅ [%s] finish 工具调用，结束循环", ctx)
                await self._save_tools_conversation(history, _total_input_tokens, _total_output_tokens, int((time.time()-_t0)*1000))
                return {"messages": history, "rounds": round_no + 1, "finished": True}

        logger.warning("[%s] Tool-use 达到最大轮数 %d，强制结束", ctx, max_rounds)
        await self._save_tools_conversation(history, _total_input_tokens, _total_output_tokens, int((time.time()-_t0)*1000))
        return {"messages": history, "rounds": max_rounds, "finished": False}

    def stream_tool_round(self, messages, tools, system, **options):
        return self._iter_tool_chunks(messages, tools, system, **options)

    def stream_cli_round(
        self, messages: list, temperature: float, max_tokens: int,
        resume_session_id: str = "", timeout_override: float | None = None,
    ) -> AsyncGenerator[dict, None]:
        return self._call_cli_stream(messages, temperature, max_tokens,
                                     resume_session_id=resume_session_id, timeout_override=timeout_override)

    async def _iter_tool_chunks(
        self,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
        system: str,
        temperature: float,
        max_tokens: int,
        enable_thinking: bool = False,
        thinking_budget: int = 8000,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """统一工具调用事件流：按 api_format 产出归一化 chunk。

        事件类型：text_delta / thinking_delta / thinking_done / tool_use_block / stop / error
        - anthropic：走流式 _call_anthropic_tools_stream
        - openai 兼容（含混元 HY）：无流式 tool-use，非流式 _call_openai_tools 拉全量后包装
        """
        if self.api_format == "anthropic":
            stream = self._call_anthropic_tools_stream(
                messages, tools, system, temperature, max_tokens,
                enable_thinking=enable_thinking, thinking_budget=thinking_budget,
            )
            async with aclosing(stream):
                async for chunk in stream:
                    yield chunk
            return

        resp = await self._call_openai_tools(messages, tools, system, temperature, max_tokens)
        if resp is None:
            yield {"type": "error", "message": "LLM 调用失败，详见后端日志"}
            return
        for block in resp.get("content", []):
            if block.get("type") == "text":
                yield {"type": "text_delta", "delta": block.get("text", "")}
            elif block.get("type") == "tool_use":
                yield {
                    "type": "tool_use_block",
                    "id": block.get("id", ""),
                    "name": block.get("name", ""),
                    "input": block.get("input", {}),
                }
        yield {
            "type": "stop",
            "stop_reason": resp.get("stop_reason", "end_turn"),
            "usage": resp.get("usage", {}),
        }

    async def _chat_with_tools_stream(
        self,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
        tool_executor,
        max_rounds: int = 10,
        temperature: float = 0.3,
        max_tokens: int = 16000,
        system: str = "",
        budget=None,   # Optional[query_engine.Budget]
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """
        带工具的 ReAct 流式循环。
        yield 事件（前端直接消费）：
          text_delta / tool_start / tool_done / action / error / round_done / message_done
          budget_exceeded（预算超限时）
        """
        ctx = context_label(self._context)
        history = list(messages)  # 不修改原始列表

        if not self.is_configured:
            yield {"type": "text_delta", "delta": "[LLM 未配置，无法回复]"}
            yield {"type": "message_done", "rounds": 0}
            return

        # CLI 模式：tools 由 MCP server 提供，不需要文本协议注入
        if self.api_format == "cli":
            logger.info("[%s] CLI 模式流式降级（tools 由 MCP 提供）", ctx)
            if system:
                all_messages = [{"role": "system", "content": system}] + list(messages)
            else:
                all_messages = list(messages)
            response = await self._chat(all_messages, temperature=temperature, max_tokens=max_tokens)
            yield {"type": "text_delta", "delta": response}
            yield {"type": "message_done", "rounds": 1, "cli_fallback": True}
            return


        _total_input = 0
        _total_output = 0
        _t0 = time.time()

        for round_no in range(max_rounds):
            # 预算检查（每轮开始前）
            if budget is not None:
                if reason := budget.check():
                    logger.warning("[%s] 预算超限，中断流式循环: %s", ctx, reason)
                    yield {"type": "budget_exceeded", "reason": reason}
                    yield {"type": "message_done", "rounds": round_no}
                    return
            logger.info("🔄 [%s] 流式 Tool-use 第 %d 轮", ctx, round_no + 1)

            current_text = ""
            tool_use_blocks: List[Dict] = []
            stop_reason = "end_turn"

            async for ev in self._iter_tool_chunks(
                history, tools, system, temperature, max_tokens
            ):
                etype = ev["type"]

                if etype == "text_delta":
                    current_text += ev["delta"]
                    yield ev  # 直接透传给前端

                elif etype == "tool_use_block":
                    tool_use_blocks.append(ev)

                elif etype == "stop":
                    stop_reason = ev.get("stop_reason", "end_turn")
                    usage = ev.get("usage", {})
                    round_input  = usage.get("input_tokens",  0) or 0
                    round_output = usage.get("output_tokens", 0) or 0
                    _total_input  += round_input
                    _total_output += round_output
                    # 消耗预算（Token + 1 轮）
                    if budget is not None:
                        budget.consume(tokens=round_input + round_output, turns=1)

                elif etype == "error":
                    yield ev
                    return

            # 把 assistant 回复存入历史（重建 content blocks 格式）
            assistant_content: List[Dict] = []
            if current_text:
                assistant_content.append({"type": "text", "text": current_text})
            for tb in tool_use_blocks:
                assistant_content.append({
                    "type": "tool_use",
                    "id": tb["id"],
                    "name": tb["name"],
                    "input": tb["input"],
                })
            history.append({"role": "assistant", "content": assistant_content})

            # 没有工具调用 → 对话结束
            if stop_reason != "tool_use" or not tool_use_blocks:
                logger.info("✅ [%s] 流式 Tool-use 完成（%d 轮）", ctx, round_no + 1)
                await self._save_tools_conversation(
                    history, _total_input, _total_output, int((time.time() - _t0) * 1000)
                )
                yield {"type": "message_done", "rounds": round_no + 1}
                return

            # 执行工具，推 tool_start / tool_done 事件
            tool_results = []
            for tb in tool_use_blocks:
                tool_name = tb["name"]
                tool_input = tb["input"]
                tool_use_id = tb["id"]

                logger.info("🔧 [%s] 流式调用工具: %s", ctx, tool_name)
                yield {"type": "tool_start", "tool": tool_name, "tool_use_id": tool_use_id,
                       "input": {k: str(v)[:80] for k, v in (tool_input or {}).items()}}

                result_text = await tool_executor.execute(tool_name, tool_input)

                # 从 executor 取最新的 summary（tool_done 已推送过了，这里同步 yield）
                summary = ""
                if tool_executor.thinking_steps:
                    summary = tool_executor.thinking_steps[-1].get("summary", "")
                yield {"type": "tool_done", "tool": tool_name, "summary": summary}

                # 检查是否有 action 卡片需要推
                current_action = tool_executor.primary_action_result
                if current_action and current_action.get("type") not in ("error",):
                    yield {"type": "action", **current_action}

                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": tool_use_id,
                    "content": result_text,
                })

                if tool_name == "finish":
                    history.append({"role": "user", "content": tool_results})
                    await self._save_tools_conversation(
                        history, _total_input, _total_output, int((time.time() - _t0) * 1000)
                    )
                    yield {"type": "message_done", "rounds": round_no + 1}
                    return

            history.append({"role": "user", "content": tool_results})

        logger.warning("[%s] 流式 Tool-use 达到最大轮数 %d", ctx, max_rounds)
        await self._save_tools_conversation(
            history, _total_input, _total_output, int((time.time() - _t0) * 1000)
        )
        yield {"type": "message_done", "rounds": max_rounds}

    async def test_connection(self) -> Dict[str, Any]:
        """测试 LLM 连接"""
        if self.api_format == "cli" and (error := cli_command_error(self.cli_type, self.cli_cmd)):
            return {"status": "error", "message": error}
        if not self.is_configured:
            return {"status": "not_configured", "message": "LLM 未配置"}

        # CLI 模式：检查可执行文件是否存在，并尝试 --version
        if self.api_format == "cli":
            resolved = shutil.which(self.cli_cmd)
            if not resolved:
                return {"status": "error", "message": f"找不到 CLI 工具: {self.cli_cmd}（请确认已安装并在 PATH 中）"}
            proc = None
            flag = "--help" if self.cli_type == "agy" else "--version"
            try:
                # Windows 下 .cmd/.bat 需要 cmd /c；Cursor 直调 node.exe
                cmd_prefix = self._resolve_cmd(self.cli_cmd, self.cli_type)
                proc = await create_background_process(
                    *cmd_prefix, flag,
                    stdout=_asyncio.subprocess.PIPE,
                    stderr=_asyncio.subprocess.PIPE,
                )
                stdout, stderr = await _asyncio.wait_for(proc.communicate(), timeout=10)
                if proc.returncode != 0:
                    return {"status": "error", "message": f"CLI {flag} 失败（退出码 {proc.returncode}）"}
                if self.cli_type == "agy":
                    help_text = self._decode_cli_text(stdout + stderr)
                    if not all(option in help_text for option in ("--conversation", "--print-timeout", "--input-format")):
                        return {"status": "error", "message": "命令没有返回 agy 的帮助信息，请检查路径或升级 agy。"}
                    return {"status": "ok", "message": "Antigravity CLI（agy）可执行文件已验证"}
                version_str = (stdout or stderr).decode("utf-8", errors="replace").strip()[:100]
                logger.info("🖥️  CLI 连接测试通过: %s", version_str)
                return {
                    "status": "ok",
                    "message": f"CLI 就绪 (type={self.cli_type})",
                    "response": version_str,
                }
            except _asyncio.TimeoutError:
                await kill_process_tree(proc)
                return {"status": "error", "message": f"CLI {flag} 超时: {self.cli_cmd}"}
            except Exception as e:
                return {"status": "error", "message": str(e)}

        try:
            logger.info("🔗 测试 LLM 连接: %s (%s)", self.base_url, self.api_format)
            result = await self.generate("Hello, respond with 'ok'.")
            if result.startswith("[LLM_UNAVAILABLE]"):
                logger.warning("🔗 LLM 连接测试失败：调用已降级（详见上方错误日志）")
                return {
                    "status": "error",
                    "message": "LLM 调用失败（已降级到规则引擎）。常见原因：模型名 / API Key / 网络不可达。详见后端日志。",
                }
            logger.info("🔗 LLM 连接测试通过")
            return {
                "status": "ok",
                "message": f"连接正常 (format={self.api_format})",
                "response": result[:100],
            }
        except Exception as e:
            logger.error("🔗 LLM 连接测试失败: %s", e)
            return {"status": "error", "message": str(e)}

    def _fallback_response(self, messages: List[Dict[str, str]]) -> str:
        """LLM 不可用时的降级响应"""
        if not self.is_configured:
            logger.warning("LLM 未配置（缺少 LLM_BASE_URL 或 LLM_API_KEY），使用规则引擎降级。请配置 .env 文件。")
        else:
            logger.warning("LLM 调用失败，使用规则引擎降级。")
        return "[LLM_UNAVAILABLE] LLM 服务不可用，使用规则引擎降级处理。"
