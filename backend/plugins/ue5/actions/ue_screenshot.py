"""
UEScreenshotAction — 启动 UE 游戏截效果图（v0.19.x）

用 UnrealEditor.exe <.uproject> -game 启动游戏，发送 HighResShot 命令截图后退出。
类似 Web 项目的 Playwright 截图，用于 DevAgent 自测 / CI / 交付报告。

命令行：
  UnrealEditor.exe <.uproject>
    -game            # 游戏模式（不开编辑器 UI）
    -windowed        # 窗口模式（不全屏）
    -ResX=1280 -ResY=720
    -ExecCmds="HighResShot 1920x1080 filename=ue_preview.png; Exit"
    -unattended -nopause -nosplash -novsync

注意：
  - 需要 GPU（不支持 -nullrhi，无 GPU 时截图为黑屏）
  - 首次启动需着色器编译（可能 1-3 分钟）
  - 截图保存到 <project>/Saved/Screenshots/WindowsEditor/
  - 需要项目有默认地图（空骨架项目截图全黑，但能验证启动不崩）

输入 context:
    engine_path           引擎根目录（优先）。未给从 uproject 解析
    uproject_path         .uproject 绝对路径
    screenshot_width      默认 1920
    screenshot_height     默认 1080
    timeout_seconds       默认 180（首次启动 + 着色编译可能 2-3 分钟）
    output_dir            截图输出目录（默认 <project_git_root>/screenshots/）
    log_callback          async(str) → None

输出 data:
    {
      "status": "success" | "no_screenshot" | "error",
      "screenshots": [<绝对路径>, ...],
      "screenshot_count": int,
      "duration_ms": int,
      "command": "...",
      "engine_used": {...},
      "message": "...",
    }
"""
from __future__ import annotations

import asyncio
import logging
import shutil
import time
from pathlib import Path
from uuid import uuid4
from typing import Any, Dict, List

from actions.base import ActionResult
from plugins.ue5.process_action import UEProcessAction, notify
from plugins.ue5 import command_trace
from config import BASE_DIR
from engines.ue_resolver import resolve_project_engine, verify_engine

logger = logging.getLogger("actions.ue_screenshot")


def _screenshot_directories(context, up):
    # 截图保存到 backend/chat_images/ue_screenshots/（持久化，不在 git 管理的项目目录内）
    # 由现有 chat_images API serve，可直接在前端显示
    project_id = context.get("project_id")
    if context.get("output_dir"):
        output_dir = Path(context["output_dir"])
    else:
        # backend/chat_images/ue_screenshots/<project_id>/
        base = BASE_DIR / "chat_images" / "ue_screenshots"
        output_dir = base / (project_id or "unknown")
    output_dir.mkdir(parents=True, exist_ok=True)

    # UE 原生截图目录
    ue_shot_dir = up.parent / "Saved" / "Screenshots" / "WindowsEditor"
    ue_shot_dir.mkdir(parents=True, exist_ok=True)
    return output_dir, ue_shot_dir


class UEScreenshotAction(UEProcessAction):
    """启动 UE 游戏截效果图（类比 Web 的 Playwright 截图）"""

    available_for_traits = {"any_of": ["engine:ue5", "engine:ue4"]}

    @property
    def name(self) -> str:
        return "ue_screenshot"

    @property
    def description(self) -> str:
        return "启动 UE 游戏截效果图，存入项目截图目录"

    async def run(self, context: Dict[str, Any]) -> ActionResult:
        sop_cfg = context.get("sop_config") or {}
        width = int(context.get("screenshot_width") or sop_cfg.get("screenshot_width") or 1920)
        height = int(context.get("screenshot_height") or sop_cfg.get("screenshot_height") or 1080)
        # Editor 全加载约需 300s（含 DDC/plugin 初始化 + 关卡加载）
        # 首次冷启动 5min，后续 ~300s 稳定（已验证 MyFPS UE5.7 实测 304s）
        timeout_seconds = int(context.get("timeout_seconds") or sop_cfg.get("timeout_seconds") or 300)

        log_cb = context.get("log_callback")

        _log = self.log_sink(logger, log_cb)

        uproject_path = await UEProcessAction.locate_uproject(context, _log, "screenshot")
        engine_path = context.get("engine_path") or context.get("ue_engine_path")
        await _log(f"[screenshot] 入参 engine={engine_path or '(无)'}  uproject={uproject_path or '(无)'}")

        # 解析引擎
        engine_info = None
        if engine_path:
            engine_info = verify_engine(engine_path)
        elif uproject_path:
            engine_info = resolve_project_engine(uproject_path)
        else:
            return _err("缺 engine_path 和 uproject_path")

        if not engine_info or not engine_info.path:
            return _err("无法定位 UE 引擎")

        if not uproject_path or not Path(uproject_path).is_file():
            return _err(f".uproject 不存在: {uproject_path}")

        up = Path(uproject_path)

        # UnrealEditor.exe
        editor_exe = Path(engine_info.path) / "Engine" / "Binaries" / "Win64" / "UnrealEditor.exe"
        if not editor_exe.is_file():
            # UE4 fallback
            editor_exe = Path(engine_info.path) / "Engine" / "Binaries" / "Win64" / "UE4Editor.exe"
            if not editor_exe.is_file():
                return _err(f"找不到 UnrealEditor.exe: {editor_exe.parent}")

        await _log(f"[screenshot] 引擎: {engine_info.path} ({engine_info.version})")

        output_dir, ue_shot_dir = _screenshot_directories(context, up)

        # 组命令
        shot_filename = f"ue_preview_{uuid4().hex}.png"
        # Editor 模式截图（不加 -game，直接截 Viewport）
        # 优点：不需要等着色器编译，启动快（30-60s）
        # 截图保存到 Saved/Screenshots/WindowsEditor/
        # Editor Viewport 截图：打开关卡编辑器，截活跃 Viewport 后退出
        # 不需要着色器编译（Editor 模式比 -game 快很多，约 30-90s）
        cmd = [
            str(editor_exe),
            str(up),
            "-nosplash",
            "-nologo",
            f"-ExecCmds=HighResShot {width}x{height} filename={shot_filename}; Exit",
        ]
        cmd_str = " ".join(str(c) for c in cmd)
        await _log(f"[screenshot] cmd: {cmd_str}")
        await command_trace.emit_ue_step(context, "UE 截图", "start")
        trace_cwd = str(up.parent)
        await _log(f"[screenshot] 打开 Editor 截关卡视图（30-90s）...")

        # 启动进程（线程模式，与 UBT 同方案）
        t0 = time.monotonic()

        try:
            proc = self.spawn_tool(cmd)
        except Exception as e:
            err_detail = f"{type(e).__name__}: {e!r}"
            return await command_trace.seal_ue_command(
                context,
                _err(f"启动 UnrealEditor 异常: {err_detail}"),
                source="ue_screenshot", tool="ue-cmd", step_name="UE 截图",
                command=cmd_str, cwd=trace_cwd, exit_code=-1, status="error",
                output=err_detail, ok=False, reason="启动 UnrealEditor 异常",
            )

        paths = [ue_shot_dir / shot_filename, ue_shot_dir.parent / "Windows" / shot_filename,
                 ue_shot_dir.parent / shot_filename]
        async with self.output_of(proc, trim=True) as output:
            await _log(f"[screenshot] subprocess pid={proc.pid}")
            shot, collected = await _wait_for_screenshot(output, paths, t0 + timeout_seconds, log_cb)
        found_shots = [shot] if shot is not None else []
        duration_ms = int((time.monotonic() - t0) * 1000)

        # 拷贝到项目 screenshots 目录
        saved_paths: List[str] = []
        for src in found_shots[:3]:
            dst = output_dir / src.name
            try:
                shutil.copy2(src, dst)
                saved_paths.append(str(dst))
                await _log(f"[screenshot] 已保存: {dst}")
            except OSError as e:
                await _log(f"[screenshot] 拷贝失败: {e}")

        output = "\n".join(collected)
        if saved_paths:
            shot_msg = f"截图 {len(saved_paths)} 张（{duration_ms // 1000}s）"
            return await command_trace.seal_ue_command(
                context,
                ActionResult(
                    success=True,
                    data={
                        "status": "success",
                        "screenshots": saved_paths,
                        "screenshot_count": len(saved_paths),
                        "duration_ms": duration_ms,
                        "command": cmd_str,
                        "engine_used": engine_info.to_dict(),
                        "message": shot_msg,
                    },
                    message=shot_msg,
                ),
                source="ue_screenshot", tool="ue-cmd", step_name="UE 截图",
                command=cmd_str, cwd=trace_cwd, exit_code=0, status="success",
                duration_ms=duration_ms, output=output, ok=True,
            )
        await _log("[screenshot] 未找到截图文件（项目可能无默认地图，或 GPU 不可用导致黑屏）")
        miss_msg = "未找到截图，项目可能无默认地图或 GPU 不可用"
        return await command_trace.seal_ue_command(
            context,
            ActionResult(
                success=False,
                data={
                    "status": "no_screenshot",
                    "screenshots": [],
                    "screenshot_count": 0,
                    "duration_ms": duration_ms,
                    "command": cmd_str,
                    "engine_used": engine_info.to_dict(),
                    "message": miss_msg,
                    "partial_log": "\n".join(collected[-30:]),
                },
                message=miss_msg,
            ),
            source="ue_screenshot", tool="ue-cmd", step_name="UE 截图",
            command=cmd_str, cwd=trace_cwd, exit_code=1, status="error",
            duration_ms=duration_ms, output=output, ok=False, reason=miss_msg,
        )


def _completed_png(paths):
    # 写入中的 PNG 也已经有文件名；等到 IEND 才能终止编辑器并复制。
    for path in paths:
        try:
            with path.open("rb") as stream:
                if stream.read(8) != b"\x89PNG\r\n\x1a\n":
                    continue
                stream.seek(-12, 2)
                if stream.read() == b"\x00\x00\x00\x00IEND\xaeB\x60\x82":
                    return path
        except OSError:
            continue
    return None


async def _wait_for_screenshot(output, paths, deadline, log_cb):
    collected = []
    eof = False
    while (remaining := deadline - time.monotonic()) > 0:
        if (shot := _completed_png(paths)) is not None:
            await output.stop()
            return shot, collected
        if eof:
            if output.proc.poll() is not None:
                break
            await asyncio.sleep(min(remaining, 0.2))
            continue
        try:
            line = await asyncio.wait_for(output.queue.get(), min(remaining, 1))
        except asyncio.TimeoutError:
            continue
        if line is output.eof:
            eof = True
        else:
            collected.append(line)
            await notify(log_cb, line)
    await output.stop()
    return _completed_png(paths), collected


def _err(msg: str) -> ActionResult:
    return ActionResult(
        success=False,
        data={"status": "error", "screenshots": [], "message": msg},
        error=msg,
    )
