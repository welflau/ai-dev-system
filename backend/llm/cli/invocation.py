"""执行一次 CLI 调用。工单上下文与进程登记由宿主注入。"""
import asyncio
from contextlib import aclosing
from dataclasses import dataclass
import json
import logging
import time
from typing import Any, AsyncGenerator, Callable, Dict, List, Optional

from llm.cli.adapters import cli_command_error
from llm.cli.launch import prepare_cli
from llm.cli.agy import agy_resume_missing
from llm.cli.agy_acp import read_project_turn
from llm.cli.reader import StreamOutput, read_stderr, read_stdout
from llm.cli.runner import _await_cancelled, finish_process, next_item, start_process
from llm.cli.ticket_feed import TicketFeed
from events import event_manager

logger = logging.getLogger("llm")

# 没有调用方预算时，单次 CLI 调用的总时长上限（秒）。
CLI_HARD_CAP_S = 1800


@dataclass(frozen=True)
class CliHooks:
    context: Any
    register: Callable
    unregister: Callable
    was_aborted: Callable
    abort_event: Callable
    kill: Callable
    append: Callable


class CliInvocationMixin:
    async def _call_cli(
        self,
        messages: List[Dict],
        temperature: float,
        max_tokens: int,
    ) -> tuple:
        """通过本地 CLI 子进程调用 LLM，返回 (response_text, usage_dict)"""
        if self.cli_type == "agy":
            return await self._call_cli_via_stream(messages, temperature, max_tokens)
        hooks = self._cli_hooks()
        launch = await prepare_cli(self, messages, hooks.context)
        proc = None
        _cli_tid = hooks.context.ticket_id or ""
        try:
            proc = await start_process(launch.args, use_stdin=launch.use_stdin, env=launch.env, cwd=launch.cwd)
            hooks.register(proc, ticket_id=_cli_tid)
            if hooks.was_aborted():
                await hooks.kill(proc)
                return "[已停止]", None

            if launch.streaming:
                full_text = await self._parse_cli_stream(proc, launch.stdin_data)
            else:
                try:
                    stdout, stderr = await asyncio.wait_for(
                        proc.communicate(input=launch.stdin_data), timeout=self.cli_timeout
                    )
                except asyncio.TimeoutError:
                    await hooks.kill(proc)
                    logger.error("CLI 调用超时（%ds）: %s", self.cli_timeout, self.cli_cmd)
                    return self._fallback_response(messages), None
                if hooks.was_aborted():
                    return "[已停止]", None

                if proc.returncode != 0:
                    err_msg = self._decode_cli_text(stderr)[:500]
                    logger.error("CLI 调用失败 (rc=%d): %s", proc.returncode, err_msg)
                    return f"[CLI错误] {err_msg}", None

                full_text = self._decode_cli_text(stdout).strip()
                stderr_text = self._decode_cli_text(stderr).strip()
                if not full_text and stderr_text:
                    logger.warning("CLI stdout 为空，stderr: %s", stderr_text[:200])
                    return f"[CLI错误] {stderr_text[:500]}", None

            return full_text, {"input_tokens": None, "output_tokens": None}

        except asyncio.CancelledError:
            if proc is not None:
                await hooks.kill(proc)
            raise
        except FileNotFoundError:
            logger.error("CLI 可执行文件不存在: %s", self.cli_cmd)
            return self._fallback_response(messages), None
        except Exception as e:
            logger.error("CLI 调用异常: %s", e)
            return self._fallback_response(messages), None
        finally:
            if proc is not None:
                hooks.unregister(proc)
            launch.cleanup.close()

    async def _parse_cli_stream(self, proc, stdin_data: bytes) -> str:
        """
        解析 stream-json 格式的 CLI 输出，返回拼接后的完整文本。
        stream-json 每行一个 JSON 对象，文本在：
          {"type":"assistant","message":{"content":[{"type":"text","text":"..."}]}}
        """
        hooks = self._cli_hooks()

        # 先写入 stdin
        if stdin_data and proc.stdin:
            proc.stdin.write(stdin_data)
            await proc.stdin.drain()
            proc.stdin.close()

        full_text = ""
        try:
            loop = asyncio.get_running_loop()
            # 无工单的流式路径同样按「无输出」判卡死；总时长兜底用硬上限
            hard_deadline = loop.time() + CLI_HARD_CAP_S

            async def _read_lines():
                nonlocal full_text
                # 不用 async for：超长行会抛 LimitOverrunError 并中断整次调用
                while True:
                    if loop.time() >= hard_deadline:
                        raise asyncio.TimeoutError
                    if hooks.was_aborted():
                        await hooks.kill(proc)
                        if not full_text:
                            full_text = "[已停止]"
                        break
                    try:
                        raw_line = await asyncio.wait_for(proc.stdout.readline(), timeout=self.cli_timeout)
                    except asyncio.LimitOverrunError as _loe:
                        logger.warning(
                            "🖥️  CLI stdout 单行过长（LimitOverrunError），丢弃该行继续: %s", _loe
                        )
                        try:
                            # 读掉直到换行，避免卡在同一超长行
                            await proc.stdout.readuntil(b"\n")
                        except Exception:
                            await proc.stdout.read(65536)
                        continue
                    if not raw_line:
                        break
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue

                    t = obj.get("type", "")
                    # assistant 消息块：提取文本（Cursor 会发累计快照，需去重）
                    if t == "assistant":
                        msg = obj.get("message", {})
                        for block in msg.get("content", []):
                            if block.get("type") == "text":
                                chunk = block.get("text", "")
                                if not chunk:
                                    continue
                                if chunk.startswith(full_text) and len(chunk) > len(full_text):
                                    full_text = chunk
                                elif chunk not in full_text:
                                    full_text += chunk
                    # result 块：最终结果文本（成功时）
                    elif t == "result":
                        if obj.get("is_error"):
                            errors = obj.get("errors", [])
                            if errors and not full_text:
                                full_text = f"[CLI错误] {errors[0][:300]}"
                        else:
                            result_text = obj.get("result", "") or ""
                            if result_text and not full_text:
                                full_text = result_text

            await _read_lines()
        except asyncio.TimeoutError:
            proc.kill()
            logger.error("CLI 流式读取超时（%ds 无输出）", self.cli_timeout)
            if not full_text:
                full_text = self._fallback_response([])
        except asyncio.LimitOverrunError as e:
            # 兜底：不应再冒泡到整次 CLI 失败（上面已按行处理）
            logger.error("CLI 流式读取 LimitOverrunError: %s", e)
            if not full_text:
                full_text = self._fallback_response([])

        # 等进程结束
        try:
            await asyncio.wait_for(proc.wait(), timeout=5)
        except TimeoutError:
            await hooks.kill(proc)

        return full_text.strip()

    async def _call_cli_via_stream(
        self,
        messages: List[Dict],
        temperature: float,
        max_tokens: int,
    ) -> tuple:
        """
        供 chat() 在工单上下文使用：消费 _call_cli_stream，拼完整文本返回。
        流式过程中已由 _call_cli_stream 推送 ticket_llm_token，前端可显示思考过程。
        """
        hooks = self._cli_hooks()
        parts: list = []
        usage = {"input_tokens": None, "output_tokens": None}
        # 立刻推一条占位，避免长时间无 token 时前端完全空白，同时在累加流中标记新一次调用起点
        if hooks.context.ticket_id and hooks.context.project_id:
            try:
                _hdr = (
                    f"\n── ⏳ 调用模型 ({hooks.context.agent_type or 'Agent'}"
                    f"{' · ' + hooks.context.action if hooks.context.action else ''}) ──\n"
                )
                hooks.append(hooks.context.ticket_id, _hdr)
                await event_manager.publish_to_project(
                    hooks.context.project_id, "ticket_llm_token",
                    {"ticket_id": hooks.context.ticket_id,
                     "agent": hooks.context.agent_type or "Agent",
                     "delta": _hdr, "kind": "status"},
                )
            except Exception as exc:
                logger.warning("CLI 工单状态提示发送失败: %s", exc)
        try:
            async for ev in self._call_cli_stream(
                messages, temperature, max_tokens, record_conversation=self.cli_type != "agy",
            ):
                et = ev.get("type", "")
                if et in ("text_delta", "thinking_delta"):
                    delta = ev.get("delta") or ""
                    if delta and et == "text_delta":
                        parts.append(delta)
                elif et == "cli_timeout" and hooks.context.agent_type == "DevAgent":
                    return "[LLM_UNAVAILABLE] CLI 生成超时，未采用截断的代码", None
                elif et == "error":
                    if hooks.context.agent_type == "DevAgent":
                        return "[LLM_UNAVAILABLE] CLI 异常退出，未采用不完整的开发产物", None
                    return self._fallback_response(messages) if not parts else "".join(parts), None
                elif et == "stop" and self.cli_type == "agy":
                    usage.update(ev.get("usage", {}))
        except Exception as e:
            logger.error("CLI via-stream 异常: %s", e)
            if not parts or hooks.context.agent_type == "DevAgent":
                return self._fallback_response(messages), None
        text = "".join(parts).strip()
        if not text:
            return self._fallback_response(messages), None
        return text, usage

    async def _call_cli_stream(
        self,
        messages: List[Dict],
        temperature: float,
        max_tokens: int,
        resume_session_id: str = "",
        timeout_override: Optional[float] = None,
        *,
        record_conversation: bool = True,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """
        流式版 CLI 调用，实时 yield text_delta 事件（供 QueryEngine CLI 模式使用）。
        stream-json 格式：每行一个 JSON，assistant 消息块里有文本。

        resume_session_id: 非空时追加 --resume <id>，让 CLI 恢复上一轮对话上下文。
        超时分两道，按「无输出」而不是总时长判断是否卡死（对齐 Claude Code / Codex）：
          idle  = cli_timeout：距上一次 CLI 输出超过这么久才判卡死，
                  模型慢但在持续输出时不会被误杀；
          total = timeout_override（没传则 CLI_HARD_CAP_S）：调用方的剩余时间预算，
                  是总时长上限，和是否在输出无关 —— 否则单轮会一直跑到
                  CLI_HARD_CAP_S，让 skill 声明的 max_seconds 形同虚设。
        """
        if timeout_override is not None and timeout_override <= 0:
            yield {"type": "cli_timeout", "timeout": 0, "partial_text": ""}
            return
        if error := cli_command_error(self.cli_type, self.cli_cmd):
            yield {"type": "text_delta", "delta": f"[CLI错误] {error}"}
            yield {"type": "stop", "stop_reason": "error", "usage": {}}
            return
        hooks = self._cli_hooks()
        idle_timeout = self.cli_timeout
        total_limit = CLI_HARD_CAP_S if timeout_override is None else timeout_override
        # 生视频工具同步等待供应商和下载，期间 CLI 几分钟不出一行，普通对话的短
        # 无输出超时会杀掉跟踪进程。只放宽这两种有明确总预算的技能，
        # 手动停止仍走同一进程回收逻辑。
        media_limit = {"director-clip-trial":1200, "director-batch-gen":2400}.get(
            (getattr(hooks.context, "skill_io", None) or {}).get("skill_id"))
        if media_limit:
            idle_timeout = max(idle_timeout, media_limit)

        # 计时从这里起：拼命令、查 cwd、起子进程都算在这次调用头上。
        # 以前这里给 _save_conversation 传的是死值 0，于是 CLI 模式（默认模型
        # 走的就是这条）所有记录耗时全是 0，看不出哪次调用慢。
        _t_start = time.monotonic()
        output = StreamOutput()
        started_reading = False

        launch = await prepare_cli(self, messages, hooks.context, resume_session_id)
        proc = None
        _cli_tid = hooks.context.ticket_id or ""
        try:
            proc = await start_process(launch.args, use_stdin=launch.use_stdin, env=launch.env, cwd=launch.cwd)
            hooks.register(proc, ticket_id=_cli_tid)
            if hooks.was_aborted():
                await hooks.kill(proc)
                yield {"type": "text_delta", "delta": "\n[已停止]"}
                yield {"type": "cli_timeout", "timeout": 0, "reason": "aborted",
                       "partial_text": ""}
                return

            if launch.stdin_data and proc.stdin:
                proc.stdin.write(launch.stdin_data)
                await proc.stdin.drain()
                proc.stdin.close()

            started_reading = True
            if launch.streaming:
                async with aclosing(self._stream_events(
                    proc, hooks, output, resume_session_id, idle_timeout, total_limit, launch,
                )) as events:
                    async for event in events:
                        yield event
            else:
                # 非流式 CLI 只在结束时一次性输出，看不到中间进展，
                # 只能按总时长卡，流式那道的「无输出」判断用不上。
                non_stream_total = min(total_limit, idle_timeout)
                try:
                    stdout, stderr = await asyncio.wait_for(
                        proc.communicate(), timeout=non_stream_total
                    )
                    output.finished = True
                    output.text = self._decode_cli_text(stdout).strip()
                    if not output.text:
                        output.text = self._decode_cli_text(stderr).strip()
                        if output.text:
                            output.text = f"[CLI错误] {output.text[:500]}"
                    yield {"type": "text_delta", "delta": output.text}
                except asyncio.TimeoutError:
                    await hooks.kill(proc)
                    yield {"type": "text_delta",
                           "delta": f"[CLI错误] 调用超时（{non_stream_total:.0f}s）"}
                    yield {"type": "cli_timeout", "timeout": non_stream_total,
                           "partial_text": ""}

        except FileNotFoundError:
            yield {"type": "text_delta", "delta": f"[CLI错误] 找不到可执行文件: {self.cli_cmd}"}
        except Exception as e:
            yield {"type": "text_delta", "delta": f"[CLI错误] {e}"}
        finally:
            try:
                if proc is not None:
                    try:
                        await finish_process(proc, finished_reading=output.finished, kill=hooks.kill)
                    finally:
                        hooks.unregister(proc)
            finally:
                launch.cleanup.close()
        _duration_ms = int((time.monotonic() - _t_start) * 1000)
        try:
            if started_reading and record_conversation:
                await self._save_conversation(messages, output.text, output.usage, _duration_ms)
        except Exception as e:
            logger.error("CLI 流式会话记录保存失败: %s", e)

        # usage 要带进 stop 事件：QueryEngine 的 CLI 分支靠它记账，
        # 否则 budget.consume() 在这条路径上根本没机会被调用，
        # 预算的 token 维度对默认模型等于不存在，只剩超时兜底。
        yield {"type": "stop", "stop_reason": "end_turn",
               "usage": {k: v for k, v in output.usage.items() if v is not None},
               "duration_ms": _duration_ms}

    async def _stream_events(self, proc, hooks, output, resume_session_id, idle_timeout, total_limit, launch):
        """读 CLI 输出。距上一次输出满 idle_timeout 秒，或总时长到 total_limit，判超时。"""
        queue: asyncio.Queue = asyncio.Queue()

        stderr_lines: list = []
        missing_resume = False

        def on_stderr(line):
            nonlocal missing_resume
            if not missing_resume and agy_resume_missing(line, resume_session_id):
                missing_resume = True
                queue.put_nowait(("resume_failed", resume_session_id))

        if launch.agy_project_prompt is not None:
            reader = read_project_turn(proc, queue, output, launch.cwd, launch.agy_project_prompt,
                                       resume_session_id, self.cli_model)
        else:
            reader = read_stdout(proc.stdout, queue, output, resume_session_id, self.cli_type)
        reader_task = asyncio.create_task(reader)
        stderr_task = asyncio.create_task(read_stderr(
            proc.stderr, self._decode_cli_text, stderr_lines,
            on_line=on_stderr if self.cli_type == "agy" and resume_session_id else None,
        ))
        loop = asyncio.get_running_loop()
        started = loop.time()
        total_deadline = started + total_limit
        idle_deadline = started + idle_timeout

        feed = TicketFeed(hooks.context, hooks.append)
        abort_ev = hooks.abort_event(hooks.context.ticket_id) if hooks.context.ticket_id else None

        try:
            while True:
                now = loop.time()
                deadline = min(total_deadline, idle_deadline)
                if deadline <= now:
                    # 两者同时到期按总预算算：那是调用方的时限，不是 CLI 卡死
                    limit = total_limit if deadline == total_deadline else idle_timeout
                    reader_task.cancel()
                    await hooks.kill(proc)
                    logger.error("CLI 流式调用超时（无输出超时 %.0fs，总时长上限 %.0fs，已等待 %.0fs）",
                                 idle_timeout, total_limit, now - started)
                    if not output.text:
                        yield {"type": "text_delta",
                               "delta": f"[CLI错误] 调用超时（{limit:.0f}s）"}
                    # 独立事件：让 QueryEngine 知道这是超时而非正常结束。
                    # 否则产物恰好写完时会误判 success（dev-notes/2026-10-16_01）
                    yield {"type": "cli_timeout", "timeout": limit,
                           "partial_text": output.text}
                    break
                kind_wait, item = await next_item(queue, abort_ev, min(deadline - now, 5.0))
                if kind_wait == "aborted":
                    reader_task.cancel()
                    await hooks.kill(proc)
                    logger.info("🛑 CLI 流式调用被工单停止打断")
                    yield {"type": "text_delta", "delta": "\n[已停止]"}
                    yield {"type": "cli_timeout", "timeout": 0, "reason": "aborted",
                           "partial_text": output.text}
                    break
                if kind_wait == "timeout":
                    # 等首包时 stdout 可能几分钟没行。刷新工单 updated_at，
                    # 避免 orchestrator 60s 僵尸门把活 CLI 打回 pending。
                    await feed.heartbeat()
                    if proc.returncode is not None:
                        break
                    continue
                if item is None:
                    output.finished = True
                    break
                # 任何一条输出都算「活着」，重新计无输出时长
                idle_deadline = loop.time() + idle_timeout
                kind, chunk = item
                if kind in ("text", "thinking"):
                    yield {"type": f"{kind}_delta", "delta": chunk}
                    await feed.add(kind, chunk)
                elif kind == "resume_failed":
                    # Session 已过期，通知上层清除旧 session_id，不再继续本次流
                    yield {"type": "cli_resume_failed", "old_session_id": chunk}
                    return
                elif kind == "session_id":
                    # Session Resume: 把 CLI session_id 上抛给调用层存 DB
                    yield {"type": "cli_session_id", "session_id": chunk}
                elif kind == "tool_start":
                    yield {"type": "cli_tool_start", "tool_use_id": chunk["tool_use_id"],
                           "name": chunk["name"], "input": chunk["input"]}
                elif kind == "tool_result":
                    yield {"type": "cli_tool_result", "tool_use_id": chunk["tool_use_id"],
                           "result": chunk["result"], **({"success": False} if chunk.get("success") is False else {})}
        except Exception as ex:
            logger.error("CLI 流式读取异常: %s", ex)
        finally:
            await _await_cancelled(reader_task)
            # 等 stderr 排空后再判断是否需要用错误信息替代空回复。
            try:
                await asyncio.wait_for(stderr_task, timeout=2)
            except Exception as exc:
                logger.debug("CLI stderr 未能读完: %s", exc)
            await feed.flush()
        # stdout 可能先到 EOF；stderr 中的续接错误仍应触发重试。
        if missing_resume:
            yield {"type": "cli_resume_failed", "old_session_id": resume_session_id}
            return
        # 进程秒退且无正文（如 Windows「命令行太长」）→ 暴露 stderr，避免前端显示「操作已完成」
        if not output.text and stderr_lines:
            err = "\n".join(stderr_lines[:5])[:500]
            if self.cli_type == "agy" and 'headless mode cannot prompt for, so it was auto-denied' in err:
                err = "agy 的非交互模式拒绝了命令：这条命令没有本次会话的执行权限。"
            output.text = f"[CLI错误] {err}"
            yield {"type": "text_delta", "delta": output.text}
