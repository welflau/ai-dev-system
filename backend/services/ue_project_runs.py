"""Run UE actions and publish the project-scoped progress events consumed by the UI."""
import asyncio
import logging
from pathlib import Path as _P
import subprocess as _sp
from typing import Any, Dict, Optional
from fastapi import HTTPException

import events
import utils
from optional_effects import best_effort

logger = logging.getLogger("api.ue_framework")


async def instantiate(project_id, req, target_dir, git):
    async def _push_log(line: str):
        with best_effort("ue_instantiate_log"):
            await events.event_manager.publish_to_project(
                project_id, "ue_instantiate_log", {"line": line}
            )

    # 启动事件
    with best_effort("ue_instantiate_started"):
        await events.event_manager.publish_to_project(
            project_id, "ue_instantiate_started",
            {
                "template": req.template_name,
                "project_name": req.project_name,
                "engine_path": req.engine_path,
                "target_dir": target_dir,
            },
        )

    await _push_log(f"[api] POST /instantiate template={req.template_name} project={req.project_name}")

    # 执行 Action（带 log_callback）
    from plugins.registry import require_action
    action = require_action("instantiate_ue_template")
    context = {
        "engine_path": req.engine_path,
        "template_name": req.template_name,
        "target_dir": target_dir,
        "project_name": req.project_name,
        "allow_overwrite": req.allow_overwrite,
        "copy_content_assets": req.copy_content_assets,
        "install_ucp": req.install_ucp,
        "log_callback": _push_log,
    }
    from database import db
    from git_policy import project_policy
    policy = await project_policy(db, project_id)
    can_commit = policy.commits and git.repo_exists(project_id) and _P(target_dir).resolve() == git._repo_path(project_id).resolve()
    if can_commit:
        rc, dirty, err = await git._run_git(target_dir, "status", "--porcelain", "-uall")
        if rc or dirty:
            # 模板可包含成千个二进制文件；无法确认所有权时不接管工作区。
            if req.allow_overwrite:
                raise HTTPException(409, "工作区已有修改，请先审阅再覆盖 UE 模板：" + (dirty or err)[:400])
            can_commit = False
    result = await action.run(context)
    if not result.success:
        data = result.data or {}
        await _push_log(f"[error] {result.error or data.get('message') or '实例化失败'}")
        raise HTTPException(400, result.error or data.get("message") or "实例化失败")
    git_commit = None
    if can_commit and result.data.get("generated_paths"):
        msg = req.commit_message or f"feat: 基于 {req.template_name} 生成 UE 项目框架"
        git_commit = await git.commit(project_id, msg, author="UEEditorAgent", paths=result.data["generated_paths"])
        if git_commit and policy.push:
            await git.push(project_id, protect_primary=True)
    # 完成事件（原有）
    with best_effort("ue_framework_instantiated"):
        await events.event_manager.publish_to_project(
            project_id,
            "ue_framework_instantiated",
            {
                "template": req.template_name,
                "project_name": req.project_name,
                "files_created": result.data.get("files_created"),
                "uproject_path": result.data.get("uproject_path"),
                "git_commit": git_commit,
            },
        )

    await _push_log(
        f"[done] 实例化完成 · {result.data.get('files_created')} 文件 · commit={git_commit or '(无)'}"
    )

    return {
        **result.data,
        "git_commit": git_commit,
    }


async def playtest(project_id, req):
    async def _log_cb(line: str):
        with best_effort("ue_playtest_log"):
            await events.event_manager.publish_to_project(
                project_id, "ue_playtest_log", {"line": line},
            )
    from plugins.registry import require_action
    action = require_action("ue_playtest")
    context: Dict[str, Any] = {
        "project_id": project_id,
        "timeout_seconds": req.timeout_seconds,
        "log_callback": _log_cb,
    }
    if req.engine_path:
        context["engine_path"] = req.engine_path
    if req.test_filter:
        context["test_filter"] = req.test_filter
    if req.test_names:
        context["test_names"] = req.test_names

    with best_effort("ue_playtest_started"):
        await events.event_manager.publish_to_project(
            project_id, "ue_playtest_started",
            {"test_filter": req.test_filter or "Project.",
             "test_names": req.test_names},
        )

    try:
        result = await action.run(context)
        data = result.data or {}
        cmd_str = data.get("command")
        if cmd_str:
            await _log_cb(f"[playtest] cmd: {cmd_str}")
            await _log_cb(
                f"[playtest] exit={data.get('exit_code')} "
                f"duration={data.get('duration_ms', 0)}ms"
            )
    except Exception as e:
        logger.exception("run-playtest 后台异常")
        data = {
            "status": "error",
            "message": f"Action 异常: {e}",
            "tests": [],
            "summary": {"total": 0, "passed": 0, "failed": 0, "skipped": 0},
        }

    with best_effort("ue_playtest_result"):
        await events.event_manager.publish_to_project(
            project_id, "ue_playtest_result",
            {
                "status": data.get("status"),
                "exit_code": data.get("exit_code"),
                "duration_ms": data.get("duration_ms"),
                "summary": data.get("summary"),
                "tests": (data.get("tests") or [])[:20],
                "screenshots": (data.get("screenshots") or [])[:10],
                "message": data.get("message"),
                "command": data.get("command"),
            },
        )


async def launch_editor(project_id, repo_path, poll_ready):
    from engines.ue_resolver import resolve_project_engine
    uproject = None
    if repo_path:
        found = sorted(_P(repo_path).glob("*.uproject"))
        if found:
            uproject = str(found[0])
    if not uproject:
        raise HTTPException(400, "找不到 .uproject 文件，请先生成 UE 框架")

    # 解析引擎
    engine_info = resolve_project_engine(uproject)
    if not engine_info or not engine_info.path:
        raise HTTPException(400, "找不到 UE 引擎，请在项目设置里配置 ue_engine_path")

    editor_exe = _P(engine_info.path) / "Engine" / "Binaries" / "Win64" / "UnrealEditor.exe"
    if not editor_exe.is_file():
        raise HTTPException(400, f"找不到 UnrealEditor.exe: {editor_exe}")

    async def _push_log(msg: str):
        with best_effort("editor_launch log_added"):
            await events.event_manager.publish_to_project(project_id, "log_added", {
                "id": f"ue-editor-{utils.now_iso()}",
                "agent_type": "UE-Editor",
                "action": "editor_launch",
                "level": "info",
                "detail": msg,
                "created_at": utils.now_iso(),
            })

    # 后台启动，不等待返回（Editor 是长驻进程）
    try:
        proc = _sp.Popen(
            [str(editor_exe), uproject],
            creationflags=_sp.CREATE_NEW_PROCESS_GROUP if hasattr(_sp, 'CREATE_NEW_PROCESS_GROUP') else 0,
        )
    except Exception as e:
        raise HTTPException(500, f"启动 Editor 失败: {e}")

    await _push_log(f"[editor] 正在启动 UE Editor: {editor_exe.name} {_P(uproject).name}")
    await _push_log(f"[editor] 引擎版本: UE {engine_info.version} [{engine_info.type}]")
    await _push_log("[editor] 首次加载约 30-120 秒（shader 编译），请耐心等待…")

    # 后台轮询 UCP，传入进程句柄和 log 路径用于崩溃检测
    log_path = str(_P(uproject).parent / "Saved" / "Logs" / f"{_P(uproject).stem}.log")
    asyncio.create_task(poll_ready(project_id, _push_log, proc, log_path))

    return {
        "status": "launching",
        "uproject": uproject,
        "engine": engine_info.path,
        "hint": "UE Editor 正在启动，首次加载约 30-120 秒，日志面板会实时更新状态",
    }
