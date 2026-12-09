"""UBT 与 RunUAT 共用的执行顺序；工具各自准备命令、解释退出码。"""
from dataclasses import dataclass
import logging
from pathlib import Path
import time

from actions.base import ActionResult
from engines.ue_resolver import UEEngineInfo
from plugins.ue5 import command_trace
from plugins.ue5.process_action import ProcessOutcome, UEProcessAction


@dataclass(frozen=True)
class BuildPlan:
    command: list[str]
    project: Path
    engine: UEEngineInfo
    timeout: int
    platform: str
    configuration: str

    @property
    def display(self):
        return " ".join(f'"{c}"' if " " in c else c for c in self.command)


def build_error(message, detail=None):
    data = {"status": "error", "errors": [], "warnings": [], "message": message}
    if detail:
        data.update(detail)
    return ActionResult(success=False, data=data, message=message, error=message)


class UEBuildAction(UEProcessAction):
    tool: str
    step: str
    timeout_label: str
    tag: str
    wait_limit: int
    logger: logging.Logger

    async def run(self, context):
        emit = self.log_sink(self.logger, context.get("log_callback"))

        async def fail(message, detail=None):
            await emit(f"[error] {message}")
            return build_error(message, detail)

        plan = await self._prepare(context, emit, fail)
        if isinstance(plan, ActionResult):
            return plan
        await emit(f"[{self.tag}] cmd: {plan.display}")
        await command_trace.emit_ue_step(context, self.step, "start")

        async def seal(result, code, status, output, duration=0, reason=""):
            return await command_trace.seal_ue_command(
                context, result, source=self.name, tool=self.tool.lower(), step_name=self.step,
                command=plan.display, cwd=str(plan.project.parent), exit_code=code, status=status,
                duration_ms=duration, output=output, ok=result.success, reason=reason,
            )

        started = time.monotonic()
        try:
            proc = self.spawn_tool(plan.command)
        except FileNotFoundError as exc:
            msg = f"启动 {self.tool} 失败"
            self.logger.error("%s: %s", msg, exc)
            return await seal(await fail(f"{msg}: {plan.command[0]} 不存在或权限不足"),
                              -1, "error", repr(exc), reason=msg)
        except Exception as exc:
            msg = f"启动 {self.tool} 异常"
            self.logger.exception(msg)
            detail = f"{type(exc).__name__}: {exc!r}"
            return await seal(await fail(f"{msg}: {detail}"), -1, "error", detail, reason=msg)

        outcome = await self.collect_process(
            proc, started, plan.timeout, self.wait_limit,
            lambda: emit(f"[{self.tag}] subprocess pid={proc.pid}, 开始读 stdout (thread mode)..."),
            context.get("log_callback"), context.get("_ticket_progress_cb"),
        )
        if outcome.timed_out:
            msg = f"{self.timeout_label} 超时（{plan.timeout}s）"
            result = build_error(msg, {"duration_ms": outcome.duration_ms, "command": plan.display,
                                       "engine_used": plan.engine.to_dict(),
                                       "partial_output": "\n".join(outcome.lines[-100:])})
            return await seal(result, -1, "timeout", outcome.text, outcome.duration_ms, msg)
        result = self._result(plan, outcome)
        return await seal(result, outcome.exit_code, "success" if result.success else "error",
                          outcome.text, outcome.duration_ms, "" if result.success else result.message[:120])

    async def _prepare(self, context, emit, fail) -> BuildPlan | ActionResult:
        raise NotImplementedError

    def _result(self, plan, outcome: ProcessOutcome) -> ActionResult:
        raise NotImplementedError
