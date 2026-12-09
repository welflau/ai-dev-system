"""UEPackageAction — 调 RunUAT BuildCookRun 打包 UE 项目（v0.19.x Phase C）

UE 的「部署」≠ Web 的「起 http.server」，而是把项目 Cook + Pak + Archive 到一个
独立目录（可选平台 Win64 / Linux / Mac / Android / iOS）。

命令：
  <Engine>/Engine/Build/BatchFiles/RunUAT.bat BuildCookRun
    -project=<.uproject>
    -platform=<Win64|Linux|Mac>
    -configuration=<Development|Shipping|Test>
    -cook -stage -pak -archive -archivedirectory=<out>
    -nocompileeditor -utf8output
    -nop4 -unattended
    -build        (可选；没带就用已编译的 editor)

输入 context:
    engine_path        UE 引擎根目录（优先）。未给从 uproject 解析
    uproject_path      .uproject 绝对路径
    platform           Win64 / Linux / Mac / ...  默认 Win64
    configuration      Development / Shipping / Test  默认 Shipping
    archive_dir        产物目录，默认 <uproject_dir>/Packaged/<platform>-<config>
    timeout_seconds    默认 1800（首次 cook + shader 可能 10-30 min）
    include_build      是否先过一次 -build 编译 C++（默认 True）
    log_callback       async(str) → None 每行输出回调
    sop_config         dict 覆盖 timeout / platform / configuration

输出 data:
    {
      "status": "success" | "package_failed" | "error",
      "exit_code": int,
      "duration_ms": int,
      "command": "...",
      "archive_dir": "...",
      "archive_size_bytes": int,
      "errors": [str],      # 结构化错误文本行
      "warnings": [str],
      "raw_head": "...",
      "raw_tail": "...",
      "engine_used": {...},
      "platform": "Win64",
      "configuration": "Shipping",
    }
"""
from __future__ import annotations

from dataclasses import dataclass
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from actions.base import ActionResult
from plugins.ue5.build_action import BuildPlan, UEBuildAction
from engines.ue_resolver import (
    UEEngineInfo,
    resolve_project_engine,
    verify_engine,
)

logger = logging.getLogger("actions.ue_package")


# RunUAT 的错误/警告识别正则（宽松匹配，AutomationTool 日志不像 UBT 那么规整）
_RE_UAT_ERROR = re.compile(
    r"^(?:ERROR:|Fatal:|\*\*\*\*.*ERROR|BUILD FAILED|AutomationTool.*Exception|Unhandled Exception)",
    re.IGNORECASE,
)
_RE_UAT_WARNING = re.compile(r"^WARNING:", re.IGNORECASE)
_RE_UAT_COMPILE_ERROR = re.compile(
    r"^(?P<file>[A-Za-z]:[\\/][^(]+?)\((?P<line>\d+)\).*error", re.IGNORECASE
)


def _parse_uat_output(text: str) -> Dict[str, List[str]]:
    """解析 RunUAT stdout，抽出 errors + warnings"""
    errors: List[str] = []
    warnings: List[str] = []
    for raw in text.splitlines():
        line = raw.rstrip()
        if _RE_UAT_ERROR.search(line) or _RE_UAT_COMPILE_ERROR.match(line):
            errors.append(line[:400])
        elif _RE_UAT_WARNING.search(line):
            warnings.append(line[:200])
    return {"errors": errors[:50], "warnings": warnings[:20]}


def _dir_size_bytes(path: Path) -> int:
    total = 0
    try:
        for p in path.rglob("*"):
            if p.is_file():
                try:
                    total += p.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


@dataclass(frozen=True)
class _PackagePlan(BuildPlan):
    archive: Path


class UEPackageAction(UEBuildAction):
    """调 RunUAT BuildCookRun 打包 UE 项目"""

    tool = "RunUAT"
    step = "RunUAT 打包"
    timeout_label = "Package"
    tag = "package"
    wait_limit = 5
    logger = logger
    available_for_traits = {"any_of": ["engine:ue5", "engine:ue4"]}

    @property
    def name(self) -> str:
        return "ue_package"

    @property
    def description(self) -> str:
        return "调 RunUAT BuildCookRun 打包 UE 项目，Cook + Pak + Archive"

    async def _prepare(self, context, _log, _err_log) -> _PackagePlan | ActionResult:
        sop_cfg = context.get("sop_config") or {}
        timeout_seconds = int(
            context.get("timeout_seconds")
            or sop_cfg.get("timeout_seconds")
            or 1800
        )
        platform = (
            context.get("platform")
            or context.get("target_platform")
            or sop_cfg.get("platform")
            or "Win64"
        )
        configuration = (
            context.get("configuration")
            or context.get("target_config")
            or sop_cfg.get("configuration")
            or "Shipping"
        )
        include_build = bool(
            context.get("include_build", sop_cfg.get("include_build", True))
        )

        uproject_path = await self.locate_uproject(context, _log, "package")
        engine_path = context.get("engine_path") or context.get("ue_engine_path")
        await _log(
            f"[package] 入参 engine={engine_path or '(无)'}  uproject={uproject_path or '(无)'}  "
            f"platform={platform} config={configuration}"
        )

        # 解析引擎
        engine_info: Optional[UEEngineInfo] = None
        if engine_path:
            engine_info = verify_engine(engine_path)
        elif uproject_path:
            engine_info = resolve_project_engine(uproject_path)
        else:
            return await _err_log("缺 engine_path 和 uproject_path")

        if not engine_info or not engine_info.path:
            return await _err_log("无法定位 UE 引擎")

        if not uproject_path or not Path(uproject_path).is_file():
            return await _err_log(f".uproject 不存在: {uproject_path}")

        # RunUAT.bat
        run_uat = Path(engine_info.path) / "Engine" / "Build" / "BatchFiles" / "RunUAT.bat"
        if not run_uat.is_file():
            return await _err_log(f"找不到 RunUAT.bat: {run_uat}")

        # 归档目录
        up = Path(uproject_path)
        archive_dir = Path(
            context.get("archive_dir")
            or sop_cfg.get("archive_dir")
            or up.parent / "Packaged" / f"{platform}-{configuration}"
        )
        archive_dir.mkdir(parents=True, exist_ok=True)

        await _log(
            f"[package] 引擎 OK: {engine_info.path} ({engine_info.version} [{engine_info.type}])"
        )
        await _log(f"[package] archive_dir: {archive_dir}")

        # 组命令
        cmd = [
            str(run_uat),
            "BuildCookRun",
            f"-project={uproject_path}",
            f"-platform={platform}",
            f"-clientconfig={configuration}",
            f"-serverconfig={configuration}",
            "-cook",
            "-stage",
            "-pak",
            "-archive",
            f"-archivedirectory={archive_dir}",
            "-nocompileeditor",
            "-utf8output",
            "-nop4",
            "-unattended",
        ]
        if include_build:
            cmd.append("-build")
        return _PackagePlan(cmd, up, engine_info, timeout_seconds, platform, configuration, archive_dir)

    def _result(self, plan: _PackagePlan, outcome) -> ActionResult:
        text = outcome.text
        exit_code = outcome.exit_code
        duration_ms = outcome.duration_ms
        parsed = _parse_uat_output(text)
        errors = parsed["errors"]
        warnings = parsed["warnings"]

        archive_size = _dir_size_bytes(plan.archive)

        if exit_code == 0 and not errors:
            status = "success"
        else:
            status = "package_failed"

        head = text[:8192]
        tail = text[-8192:] if len(text) > 8192 else ""

        data: Dict[str, Any] = {
            "status": status,
            "exit_code": exit_code,
            "duration_ms": duration_ms,
            "command": plan.display,
            "archive_dir": str(plan.archive),
            "archive_size_bytes": archive_size,
            "errors": errors,
            "warnings": warnings,
            "raw_head": head,
            "raw_tail": tail,
            "engine_used": plan.engine.to_dict(),
            "platform": plan.platform,
            "configuration": plan.configuration,
        }

        size_mb = archive_size / (1024 * 1024)
        msg = (
            f"打包完成 ({size_mb:.1f} MB, {duration_ms // 1000}s)"
            if status == "success"
            else f"打包失败 ({len(errors)} errors)"
        )
        return ActionResult(
            success=(status == "success"),
            data=data,
            message=msg,
        )
