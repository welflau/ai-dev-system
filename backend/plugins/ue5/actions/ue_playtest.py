"""
UEPlaytestAction — 跑 UE Automation Framework 冒烟测试（v0.19 Phase ②A）

借道 UnrealEditor.exe 的命令行模式 + Automation 命令：
  UnrealEditor-Cmd.exe <.uproject>
    -ExecCmds="Automation RunTests <FilterOrList>;Quit"
    -nullrhi            # 无 GPU 渲染（CI 友好）
    -unattended         # 关闭交互式弹窗
    -nopause -nosplash  # 静默启动
    -buildmachine       # 减少启动日志 + disable 崩溃弹窗
    -log=<path>         # 日志写到指定路径（同时也流式推回）
    -AutomationScreenshotsDir=<dir>  # 失败时截图位置（用于排查）
    -TestExit="Automation Test Queue Empty"  # 队列跑空就退，见下方「空队列」说明

输入 context:
    engine_path         引擎根目录，优先。未给则从 uproject 解析
    uproject_path       .uproject 绝对路径。未给则从 project_id 的 git 仓库探测
    test_filter         Automation filter，默认 "Project."（只跑项目自身的测试，不跑 Engine 级）
    test_names          List[str]，直接列测试名代替 filter（互斥，填了就覆盖 filter）
    timeout_seconds     默认 600（首次可能 3-5 分钟因着色编译）
    sop_config          {timeout_seconds, test_filter, ...} 覆盖默认
    project_id          用于探测 .uproject（可选）
    log_callback        async (str) → None，每行 stdout 回调一次

输出 data:
    {
      "status": "success" | "playtest_failed" | "error",
      "exit_code": int,
      "duration_ms": int,
      "command": "...",
      "tests": [
        {"name": "...", "result": "passed"|"failed"|"skipped", "duration_ms": int|None, "errors": [str]}
      ],
      "summary": {"total": N, "passed": N, "failed": N, "skipped": N},
      "screenshots": [<path>, ...],
      "raw_head": "开头 ~8KB",
      "raw_tail": "末尾 ~8KB",
      "engine_used": {path, version, type}
    }

语义：
  - 有 Automation 结果、exit=0 且没有失败 → success
  - 明确无匹配测试、exit=0/1，无模块或崩溃错误 → success
  - exit!=0 或有任何 failed 测试  → playtest_failed（→ orchestrator reject_goto fix_issues）
  - 引擎/uproject 找不到等环境问题 → error（→ orchestrator BLOCKED）
  - 超时且已经解析出测试结果      → playtest_failed（可回开发重试）
  - 超时但没有测试行 / 模块没加载 → error（blocked，不改业务代码）
    超时不等于「环境坏了」，多半是测试自己挂住/项目里根本没测试，
    判成 error 会让工单直接 BLOCKED 等人工，把一次可自愈的失败升级成死单。
    TK-E2EREAL-09110951 就是这么死的。

「空队列」问题：
  项目里没有任何匹配 test_filter 的 Automation 测试时，`Automation RunTests` 不产生
  完成事件，`;Quit` 永远不执行，headless editor 空转到超时。无匹配测试的兼容分支
  （只接受明确的无匹配输出）本意是覆盖这种情况，但它在 proc.wait() 之后 —— 进程不退就走不到。
  所以必须靠 -TestExit 给出退出条件，让 UE 自己在队列跑空时退出。
"""
from __future__ import annotations

from dataclasses import dataclass
from uuid import uuid4
import logging
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from actions.base import ActionResult
from plugins.ue5.process_action import UEProcessAction, ProcessOutcome
from plugins.ue5 import command_trace
from plugins.ue5.actions.ue_uproject_heal import _extract_missing_modules as _missing_modules
from engines.ue_resolver import (
    UEEngineInfo,
    resolve_project_engine,
    verify_engine,
)

logger = logging.getLogger("actions.ue_playtest")


# ==================== Automation 日志解析 ====================
#
# UE 5.x Automation 典型输出（LogAutomationController 通道）：
#
#   LogAutomationController: BeginEvents: Project.Functional.Smoke
#   LogAutomationController: Test Completed. Result={Passed}  Name={Project.Functional.Smoke}
#
# 失败：
#   LogAutomationController: Error: Screenshot comparison failed for ...
#   LogAutomationController: Test Completed. Result={Failed}  Name={...}
#
# 总结：
#   LogAutomationController: Results for test Group: Project
#   LogAutomationController:  * 12 tests ran
#   LogAutomationController:  * 10 passed
#   LogAutomationController:  * 2 failed
#

# 单测完成行：Test Completed. Result={XXX}  Name={YYY}
_RE_TEST_RESULT = re.compile(
    r"LogAutomationController.*Test Completed\.\s*Result=\{(?P<result>\w+)\}.*Name=\{(?P<name>[^}]+)\}"
)

# 测试中的 error 行（归到最近一次测试）
_RE_AUTO_ERROR = re.compile(
    r"LogAutomationController:?\s*(?:Error|Warning):\s*(?P<msg>.+)$"
)

# 总结行
_RE_SUMMARY_TOTAL = re.compile(r"\*\s*(?P<n>\d+)\s+tests?\s+ran", re.IGNORECASE)
_RE_SUMMARY_PASS = re.compile(r"\*\s*(?P<n>\d+)\s+passed", re.IGNORECASE)
_RE_SUMMARY_FAIL = re.compile(r"\*\s*(?P<n>\d+)\s+failed", re.IGNORECASE)

# 测试开始（用于关联 error 到测试）
_RE_TEST_BEGIN = re.compile(
    r"LogAutomationController.*(?:BeginEvents|Test Started).*?[:=]\s*\{?(?P<name>[^}\s]+)"
)


def _parse_automation_output(text: str) -> Dict[str, Any]:
    """解析 UE Automation 日志，抽出每个测试结果 + 总体 summary"""
    tests: List[Dict[str, Any]] = []
    test_errors: Dict[str, List[str]] = {}
    current_test: Optional[str] = None

    total = None
    passed_n = None
    failed_n = None

    for raw in text.splitlines():
        line = raw.rstrip()

        mb = _RE_TEST_BEGIN.search(line)
        if mb:
            current_test = mb.group("name").strip().strip("{}").strip(",")
            continue

        mr = _RE_TEST_RESULT.search(line)
        if mr:
            result = mr.group("result").strip().lower()
            name = mr.group("name").strip()
            # 规整 result：passed/failed/skipped
            result_map = {
                "passed": "passed", "success": "passed", "pass": "passed",
                "failed": "failed", "fail": "failed", "error": "failed",
                "skipped": "skipped", "notrun": "skipped",
            }
            norm = result_map.get(result, result)
            tests.append({
                "name": name,
                "result": norm,
                "duration_ms": None,
                "errors": test_errors.pop(name, []),
            })
            current_test = None
            continue

        me = _RE_AUTO_ERROR.match(line)
        if me and current_test:
            test_errors.setdefault(current_test, []).append(me.group("msg").strip())

        # summary 抽取
        ms = _RE_SUMMARY_TOTAL.search(line)
        if ms:
            try: total = int(ms.group("n"))
            except ValueError: pass
        mp = _RE_SUMMARY_PASS.search(line)
        if mp:
            try: passed_n = int(mp.group("n"))
            except ValueError: pass
        mf = _RE_SUMMARY_FAIL.search(line)
        if mf:
            try: failed_n = int(mf.group("n"))
            except ValueError: pass

    # 补齐：有 errors 残留未关联到 Test Completed，挂到同名测试（若已存在）
    if test_errors:
        for name, errs in test_errors.items():
            matched = next((t for t in tests if t["name"] == name), None)
            if matched:
                matched["errors"].extend(errs)
            else:
                # 完全没 Test Completed：视为 failed
                tests.append({
                    "name": name, "result": "failed",
                    "duration_ms": None, "errors": errs,
                })

    # summary fallback：直接从 tests 推
    if total is None:
        total = len(tests)
    if passed_n is None:
        passed_n = sum(1 for t in tests if t["result"] == "passed")
    if failed_n is None:
        failed_n = sum(1 for t in tests if t["result"] == "failed")
    skipped_n = sum(1 for t in tests if t["result"] == "skipped")

    return {
        "tests": tests,
        "summary": {
            "total": total,
            "passed": passed_n,
            "failed": failed_n,
            "skipped": skipped_n,
        },
    }


def _find_screenshots(screenshot_dir: Path) -> List[str]:
    if not screenshot_dir.is_dir():
        return []
    # 最多列 20 张
    out = []
    for p in screenshot_dir.rglob("*"):
        if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg"):
            out.append(str(p))
            if len(out) >= 20:
                break
    return out


# ==================== Action ====================


class UEPlaytestAction(UEProcessAction):
    """v0.19：跑 UE Automation Framework 冒烟测试"""

    available_for_traits = {"any_of": ["engine:ue5", "engine:ue4"]}

    @property
    def name(self) -> str:
        return "ue_playtest"

    @property
    def description(self) -> str:
        return "调 UnrealEditor-Cmd.exe 跑 Automation Framework 测试，产出结构化测试结果"

    async def run(self, context: Dict[str, Any]) -> ActionResult:
        sop_cfg = context.get("sop_config") or {}
        timeout_seconds = int(
            context.get("timeout_seconds")
            or sop_cfg.get("timeout_seconds")
            or 600
        )
        test_filter = (
            context.get("test_filter")
            or sop_cfg.get("test_filter")
            or "Project."
        )
        test_names = context.get("test_names") or sop_cfg.get("test_names")

        log_cb = context.get("log_callback")

        _log = self.log_sink(logger, log_cb)

        async def _err_log(msg: str, detail: Optional[Dict] = None):
            await _log(f"[error] {msg}")
            return _err(msg, detail)

        try:
            plan = await _prepare(context, _log)
        except (ValueError, OSError) as exc:
            return await _err_log(str(exc))

        cmd = plan.command(test_names, test_filter)
        cmd_str = " ".join(f'"{c}"' if " " in c else c for c in cmd)
        await _log(f"[playtest] cmd: {cmd_str}")
        await command_trace.emit_ue_step(context, "UE Automation", "start")
        trace = dict(source=self.name, tool="automation", step_name="UE Automation",
                     command=cmd_str, cwd=str(plan.up.parent))

        # 执行（流式）
        # 用 subprocess.Popen + 线程队列，绕开 asyncio.create_subprocess_exec
        # 在 Windows + ProactorEventLoop 上与 UE 进程管理不兼容的问题（空异常）。

        progress_cb = context.get("_ticket_progress_cb")
        t0 = time.monotonic()

        try:
            proc = self.spawn_tool(cmd)
        except Exception as exc:
            logger.exception("启动 Editor-Cmd 失败")
            message = f"启动 Editor-Cmd 失败: {plan.editor}: {exc}"
            return await command_trace.seal_ue_command(
                context, await _err_log(message), **trace, exit_code=-1, status="error",
                output=repr(exc), ok=False, reason="启动 Editor-Cmd 失败",
            )

        outcome = await self.collect_process(
            proc, t0, timeout_seconds, 5,
            lambda: _log(f"[playtest] subprocess pid={proc.pid}, 开始读 stdout (thread mode)..."),
            log_cb, progress_cb,
        )
        await _log(f"[playtest] 进程结束 exit={outcome.exit_code} 耗时={outcome.duration_ms}ms 输出行数={len(outcome.lines)}")
        text = outcome.text
        result = _result(outcome, text, plan, cmd_str, test_filter, test_names, timeout_seconds)
        return await command_trace.seal_ue_command(
            context, result, **trace, exit_code=outcome.exit_code,
            status="timeout" if outcome.timed_out else "success" if result.success else "error",
            duration_ms=outcome.duration_ms, output=text, ok=result.success,
            reason="" if result.success else result.message[:120],
        )


@dataclass
class _PlaytestPlan:
    up: Path
    engine: UEEngineInfo
    editor: Path
    shots: Path

    def command(self, names, test_filter):
        selection = "+".join(names) if names else test_filter
        return [
            str(self.editor), str(self.up), f"-ExecCmds=Automation RunTests {selection};Quit",
            "-nullrhi", "-unattended", "-nopause", "-nosplash", "-buildmachine", "-NoSound",
            "-stdout", "-FullStdOutLogOutput", "-TestExit=Automation Test Queue Empty",
            f"-AutomationScreenshotsDir={self.shots}",
        ]


async def _prepare(context, _log):
    uproject_path = await UEProcessAction.locate_uproject(context, _log, "playtest")
    engine_path = context.get("engine_path") or context.get("ue_engine_path")
    await _log(
        f"[playtest] 入参 engine_path={engine_path or '(无)'}  uproject={uproject_path or '(无)'}"
    )

    # 解析引擎
    engine_info: Optional[UEEngineInfo] = None
    if engine_path:
        engine_info = verify_engine(engine_path)
    elif uproject_path:
        engine_info = resolve_project_engine(uproject_path)
    else:
        raise ValueError("缺 engine_path 和 uproject_path，无法定位 UE 引擎")

    if not engine_info or not engine_info.path:
        raise ValueError("无法定位 UE 引擎，请在项目设置里配置 ue_engine_path")

    if not uproject_path or not Path(uproject_path).is_file():
        raise ValueError(f".uproject 不存在: {uproject_path}")

    await _log(
        f"[playtest] 引擎 OK: {engine_info.path} "
        f"(UE {engine_info.version} [{engine_info.type}])"
    )

    # UnrealEditor-Cmd.exe 路径
    editor_cmd = Path(engine_info.path) / "Engine" / "Binaries" / "Win64" / "UnrealEditor-Cmd.exe"
    if not editor_cmd.is_file():
        # UE4 fallback
        editor_cmd = Path(engine_info.path) / "Engine" / "Binaries" / "Win64" / "UE4Editor-Cmd.exe"
        if not editor_cmd.is_file():
            raise ValueError(
                f"找不到 UnrealEditor-Cmd.exe（{engine_info.path}/Engine/Binaries/Win64/）"
            )

    # 截图目录（方便 failed 测试排查）
    up = Path(uproject_path)
    screenshot_dir = up.parent / "Saved" / "Automation" / "Screenshots" / uuid4().hex
    screenshot_dir.mkdir(parents=True, exist_ok=True)

    # 游戏模块 DLL 存在性检查（C++ 项目需先编译才能 playtest）
    proj_name = up.stem
    binaries_dir = up.parent / "Binaries" / "Win64"
    # UE5 Editor 编译产出: UnrealEditor-{ProjectName}.dll
    # UE4 / 独立包: {ProjectName}.dll 或 {ProjectName}Editor.dll
    dll_candidates = [
        binaries_dir / f"UnrealEditor-{proj_name}.dll",   # UE5 Editor
        binaries_dir / f"{proj_name}.dll",                  # UE4 Game
        binaries_dir / f"{proj_name}Editor.dll",            # UE4 Editor
    ]
    found_dll = next((p for p in dll_candidates if p.is_file()), None)
    if not found_dll:
        raise ValueError(
            f"游戏模块未编译：找不到 {dll_candidates[0].name}（及其他变体）。"
            f"请先运行「UBT 编译」再执行 Playtest。"
        )
    await _log(f"[playtest] 找到游戏模块 DLL: {found_dll.name}")
    return _PlaytestPlan(up, engine_info, editor_cmd, screenshot_dir)


_NO_TESTS = re.compile(
    r"LogAutomation\w*:[^\n]*(?:no (?:automation )?tests (?:were )?(?:matched|found)|found 0 (?:automation )?tests\b)",
    re.IGNORECASE,
)
_FATAL = re.compile(r"\b(?:fatal error:|unhandled exception:|lowlevelfatalerror\b)", re.IGNORECASE)


def _verdict(outcome, text, parsed, modules, timeout):
    summary = parsed["summary"]
    total, failed = summary["total"], summary["failed"]
    has_rows = bool(parsed["tests"]) or total > 0
    if outcome.timed_out:
        if failed:
            return "playtest_failed", f"Playtest 超时（{timeout}s）：已解析到 {failed}/{total} 个失败用例。"
        if modules or not has_rows:
            return "error", f"Playtest 超时（{timeout}s）：模块未加载或没有 Automation 测试输出。"
        return "playtest_failed", f"Playtest 超时（{timeout}s）：测试已有结论，但进程未退出。"
    if failed:
        return "playtest_failed", f"Playtest 失败 ({failed}/{total} failed)"
    if modules:
        return "error", f"Playtest 检测到模块未加载（{', '.join(modules[:5])}），按环境问题处理。"
    if _FATAL.search(text):
        return ("playtest_failed" if has_rows else "error"), f"Playtest 引擎异常退出（exit={outcome.exit_code}）"
    if not has_rows:
        if outcome.exit_code in (0, 1) and _NO_TESTS.search(text):
            return "success", "Playtest 未找到匹配用例 (0/0)"
        return "error", f"Playtest 没有 Automation 测试结果（exit={outcome.exit_code}），请检查引擎日志。"
    if outcome.exit_code == 0:
        return "success", f"Playtest 通过 ({summary['passed']}/{total}，耗时 {outcome.duration_ms // 1000}s)"
    return "playtest_failed", f"Playtest 异常退出（exit={outcome.exit_code}，{summary['passed']}/{total} 通过）"


def _result(outcome: ProcessOutcome, text, plan, command, test_filter, test_names, timeout):
    parsed = _parse_automation_output(text)
    modules = _missing_modules(text)
    status, message = _verdict(outcome, text, parsed, modules, timeout)
    data = dict(
        **parsed, status=status, exit_code=outcome.exit_code, duration_ms=outcome.duration_ms,
        command=command, screenshots=_find_screenshots(plan.shots), engine_used=plan.engine.to_dict(),
        test_filter=test_filter, test_names=test_names, module_load_errors=modules,
        raw_head=text[:8192], raw_tail=text[-8192:] if len(text) > 8192 else "",
    )
    if outcome.timed_out:
        data["timed_out"] = True
    if status == "error" or outcome.timed_out:
        data["message"] = message
    return ActionResult(success=status == "success", data=data, message=message,
                        error=message if status == "error" else None)


def _err(msg: str, detail: Optional[Dict] = None) -> ActionResult:
    data = {"status": "error", "tests": [],
            "summary": {"total": 0, "passed": 0, "failed": 0, "skipped": 0},
            "message": msg}
    if detail:
        data.update(detail)
    return ActionResult(success=False, data=data, message=msg, error=msg)
