r"""
UE 框架生成 API（v0.18 Phase A.6）

端点：
- POST /api/projects/{pid}/ue-framework/propose        仅算方案，不落地（ChatAction 也会调同一逻辑）
- POST /api/projects/{pid}/ue-framework/instantiate    真实执行模板实例化 + Git commit
- POST /api/projects/{pid}/ue-framework/baseline-compile  基线编译（调 UECompileCheckAction）
"""
from __future__ import annotations

from optional_effects import best_effort
from services import ue_project_runs
import events
import git_manager
import utils
from pathlib import Path as _P
import asyncio
import re
import subprocess as _sp
from runtime_facade import ci_strategies
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from runtime_facade import actions_ue_editor_control
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from repositories import projects as project_repo
from database import db

logger = logging.getLogger("api.ue_framework")

router = APIRouter(prefix="/api/projects/{project_id}/ue-framework", tags=["ue-framework"])


# ==================== 请求模型 ====================


class ProposeRequest(BaseModel):
    project_name_override: Optional[str] = None
    genre_hint: Optional[str] = None
    force_template: Optional[str] = None


class InstantiateRequest(BaseModel):
    template_name: str = Field(..., description="TP_FirstPerson / TP_ThirdPerson / ... / TP_Blank")
    engine_path: str = Field(..., description="UE 引擎根目录绝对路径")
    project_name: str = Field(..., description="目标项目名（rename 用），首字母+字母数字下划线")
    allow_overwrite: bool = Field(False, description="目标目录非空时是否覆盖")
    copy_content_assets: bool = Field(True, description="是否拷贝 Content/ 下的 .uasset 资产")
    install_ucp: bool = Field(False, description="v0.20 是否安装 UnrealClientProtocol 插件")
    commit_message: Optional[str] = Field(
        None, description="Git commit 消息，默认 'feat: 基于 {template} 生成 UE 项目框架'"
    )


class BaselineCompileRequest(BaseModel):
    engine_path: Optional[str] = None
    target_name: Optional[str] = None
    target_platform: str = "Win64"
    target_config: str = "Development"
    timeout_seconds: int = 600


class PlaytestRequest(BaseModel):
    """v0.19 Phase ②：UE Automation Framework 冒烟测试"""
    engine_path: Optional[str] = None
    test_filter: Optional[str] = None       # 默认 "Project."
    test_names: Optional[List[str]] = None  # 直接指定测试名；填了覆盖 filter
    timeout_seconds: int = 600


# ==================== 端点 ====================


@router.post("/propose")
async def propose(project_id: str, req: ProposeRequest):
    """只算方案，不落地。前端卡片确认前调一次拿到推荐引擎/模板 + 文件变化预览。"""
    from plugins.registry import require_action
    action = require_action("propose_ue_framework")
    context = {
        "project_id": project_id,
        "project_name_override": req.project_name_override or "",
        "genre_hint": req.genre_hint or "",
        "force_template": req.force_template or "",
    }
    result = await action.run(context)
    if not result.success:
        raise HTTPException(400, result.error or "生成方案失败")
    return result.data


@router.post("/instantiate")
async def instantiate(project_id: str, req: InstantiateRequest):
    """真跑模板实例化。用户点 [✓ 确认生成] 触发。

    同步执行（1-5s），期间通过 SSE 事件 ue_instantiate_log 推每个里程碑 log 到前端日志面板。
    返回最终结果 data（含 files_created / uproject_path / git_commit）给卡片替换 DOM 用。
    """

    proj = await project_repo.identity_and_name(db, project_id)
    if not proj:
        raise HTTPException(404, "项目不存在")

    # 用项目的 git_repo_path（custom path 或 PROJECTS_DIR/{pid}）
    repo_path = git_manager.git_manager._repo_path(project_id)
    if not repo_path:
        raise HTTPException(500, "无法确定项目仓库路径")
    target_dir = str(repo_path)

    return await ue_project_runs.instantiate(project_id, req, target_dir, git_manager.git_manager)


@router.post("/baseline-compile")
async def baseline_compile(project_id: str, req: BaselineCompileRequest):
    """对刚生成的骨架跑一次 UnrealBuildTool 验证基线。

    v0.20 改造：委托给 CI 策略 trigger_build("ubt_compile")，
    使基线编译和手动点「UBT 编译」按钮行为完全一致：
      - 在「最近构建」留一条 ci_builds 记录（可看详情/日志）
      - 通过 SSE 实时推日志
    """

    if not await project_repo.project_exists(db, project_id):
        raise HTTPException(404, "项目不存在")

    strategy = await ci_strategies().pick_for_project(project_id)
    valid_ids = {bt.id for bt in strategy.build_types()}
    if "ubt_compile" not in valid_ids:
        raise HTTPException(400, f"策略 {strategy.name} 不支持 ubt_compile")

    kwargs: Dict[str, Any] = {}
    if req.engine_path:
        kwargs["engine_path"] = req.engine_path
    if req.target_name:
        kwargs["target_name"] = req.target_name

    result = await strategy.trigger_build(
        project_id, "ubt_compile", trigger="baseline", **kwargs
    )
    return {
        "status": "started",
        "build_id": result.get("build_id"),
        "message": "基线编译已触发，可在「最近构建」查看进度和日志",
    }


@router.post("/run-playtest")
async def run_playtest(project_id: str, req: PlaytestRequest):
    """v0.19 Phase ②：跑 UE Automation Framework 测试。

    **异步**：立即返回 {status:"started"}，UnrealEditor-Cmd 后台跑。事件流：
      - ue_playtest_started 启动事件（命令 + filter）
      - ue_playtest_log     每行 Editor 输出（流式）
      - ue_playtest_result  最终结果（含 tests / summary / screenshots）
    """

    asyncio.create_task(ue_project_runs.playtest(project_id, req))
    return {"status": "started", "message": "Playtest 已在后台启动，请看实时日志"}


# ==================== v0.20 UCP 编辑态 MCP ====================

@router.get("/editor-status")
async def get_editor_status(project_id: str):
    """探测 UE Editor 是否运行 + UCP 插件是否可达（9876 端口）"""
    host, port = "127.0.0.1", 9876
    connected = await actions_ue_editor_control().probe_ucp(host, port, timeout=2.0)
    return {
        "connected": connected,
        "host": host,
        "port": port,
        "hint": (
            "UE Editor 已连接，编辑态 AI 控制可用"
            if connected
            else "Editor 未开启或 UCP 插件未启用 —— 请打开 UE Editor 并确认 UnrealClientProtocol 插件已加载"
        ),
    }


@router.post("/editor-control")
async def editor_control(project_id: str, body: Dict[str, Any]):
    """直接调用 UCP 操作（调试 / ChatAssistant 工具调用入口）"""
    from plugins.registry import require_action
    if not await project_repo.project_exists(db, project_id):
        raise HTTPException(404, "项目不存在")
    ctx = {"project_id": project_id, **body}
    result = await require_action("ue_editor_control").run(ctx)
    return {"success": result.success, "data": result.data, "message": result.message}


@router.post("/editor-launch")
async def editor_launch(project_id: str):
    """启动 UE Editor（后台进程，不阻塞）+ SSE 推启动进度"""
    project = await project_repo.engine_location(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")

    # 找 .uproject 路径
    repo_path = git_manager.git_manager._repo_path(project_id)
    return await ue_project_runs.launch_editor(project_id, repo_path, _poll_ucp_ready)


async def _poll_ucp_ready(project_id: str, push_log, proc=None, log_path: str = ""):
    """后台轮询 UCP 9876 端口；进程早退时自动读 UE log 解析错误原因"""

    # 已知错误模式 → 友好提示
    _ERROR_HINTS = [
        ("module.*could not be loaded",
         "游戏模块加载失败——请先点「编译」重新构建，或检查 .uproject 的 Plugins 声明是否完整"),
        ("plugin.*has not been turned on",
         ".uproject 缺少插件声明——系统已记录此问题，下次生成项目时会自动修复"),
        ("failed to compile",
         "编译失败——请先点「编译」按钮，查看编译日志排查错误"),
        ("out of memory",
         "内存不足——请关闭其他程序后重试"),
        ("access.*denied|permission.*denied",
         "权限不足——请以管理员身份运行，或检查文件占用"),
    ]

    def _parse_ue_log(log_file: str) -> list:
        """读取 UE log 文件，提取 Error/Warning 关键行"""
        errors = []
        try:
            p = _P(log_file)
            if not p.is_file():
                return errors
            text = p.read_text(encoding="utf-8", errors="replace")
            for line in text.splitlines()[-200:]:  # 只看最后 200 行
                if any(kw in line for kw in ["Error:", "error:", "could not be loaded",
                                              "has not been turned on", "Failed to compile"]):
                    clean = line.strip()
                    if clean and len(clean) < 300:
                        errors.append(clean)
        except (OSError, UnicodeError):
            pass
        return errors[:10]

    await asyncio.sleep(8)  # 等 Editor 初始化

    for i in range(24):  # 最多等 2 分钟
        await asyncio.sleep(5)

        # 检测 UCP 是否已就绪
        if await actions_ue_editor_control().probe_ucp(timeout=2.0):
            await push_log("✅ [editor] UE Editor 已就绪！UCP 插件已连接（9876），编辑态 AI 控制可用")
            with best_effort("ue_editor_connected: ready"):
                await events.event_manager.publish_to_project(project_id, "ue_editor_connected", {
                    "connected": True,
                    "hint": "UE Editor 已就绪，UCP 编辑态控制可用",
                })
            return

        # 检测进程是否已提前退出（崩溃/报错）
        if proc is not None and proc.poll() is not None:
            exit_code = proc.returncode
            await push_log(f"❌ [editor] Editor 进程已退出（exit={exit_code}），正在分析日志…")

            # 读 UE log 文件
            errors = _parse_ue_log(log_path)
            if errors:
                await push_log(f"[editor] 捕获到 {len(errors)} 条错误：")
                for err in errors:
                    await push_log(f"  ▷ {err}")

                # 匹配已知错误给出友好提示
                all_text = " ".join(errors).lower()
                for pattern, hint in _ERROR_HINTS:
                    if re.search(pattern, all_text, re.IGNORECASE):
                        await push_log(f"💡 [editor] 诊断：{hint}")
                        break
            else:
                await push_log(f"[editor] 未找到 UE log 文件（路径: {log_path}），请手动检查错误")

            with best_effort("ue_editor_connected: exited"):
                await events.event_manager.publish_to_project(project_id, "ue_editor_connected", {
                    "connected": False,
                    "hint": "Editor 已退出，请查看实时日志了解错误原因",
                })
            return

        if i % 3 == 2:  # 每 15 秒报一次进度
            elapsed = (i + 1) * 5 + 8
            await push_log(f"[editor] 等待 Editor 加载… ({elapsed}s)")

    await push_log("⚠️ [editor] 超时未检测到 UCP 连接（2 分钟），请确认 UnrealClientProtocol 插件已启用")
