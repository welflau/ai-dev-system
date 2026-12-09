"""
DevAgent — 开发 Agent (Role)
职责：接单开发代码 → 自测 → 开发笔记
Actions: PlanCodeChangeAction (增量) / WriteCodeAction (全新) + SelfTestAction + ReflectionAction
Mode: BY_ORDER
Watch: design_architecture

rework / fix_issues 会先调用 ReflectionAction 做结构化反思，反思结果注入
后续代码生成 Action 的 prompt（见 plan_code_change.py / write_code.py）。
详见 docs/20260419_01_Reflexion反思框架实现方案.md
"""
from ticket_stages import stage_is_running
from uuid import uuid4
from optional_effects import best_effort
import database
import git_manager
import utils
import json as _json
import json
import logging
import time
from repositories import projects as project_repo
from pathlib import Path
from typing import Any, Dict
from repositories import ticket_logs as log_repo
from agents.base import BaseAgent, ReactMode
from actions.write_code import WriteCodeAction
from actions.plan_code_change import PlanCodeChangeAction
from actions.self_test import SelfTestAction
from actions.candidate_tree import delivery_scope, recheckable_candidate
from actions.reflection import ReflectionAction
from plugins.registry import require_action, require_action_class

logger = logging.getLogger("dev_agent")


async def _finish_openspec_apply(orch, project_id, ticket_id, change_id, result, files):
    # 无任何落盘且 runner 报错/超预算 → 硬失败；all_done 未改文件仍算成功
    is_fail = (result.status in ("error", "budget_exceeded") and not files)
    is_partial = (result.status not in ("success",)) and bool(files)

    if is_fail:
        await orch._add_layer_log(
            ticket_id, project_id, action="openspec_apply_failed", layer="spec",
            level="warning",
            detail={"change_id": change_id, "status": result.status,
                    "message": (result.message or "")[:400], "rounds": result.rounds},
        )
        await orch.post_milestone_comment(
            ticket_id, project_id,
            f"📐 [规范层] **OpenSpec Apply 失败** — {result.status}: {(result.message or '')[:300]}",
            level="error",
        )
        return {
            "status": "error",
            "_openspec_apply_failed": True,
            "message": f"OpenSpec Apply 失败（{result.status}）: {result.message or ''}",
            "files": files,
            "openspec_apply": {"change_id": change_id, "status": result.status},
            "dev_result": {"files": files, "notes": result.message or ""},
        }

    await database.db.execute(
        "UPDATE tickets SET openspec_stage='applied', updated_at=? WHERE id=?",
        (utils.now_iso(), ticket_id),
    )
    action = "openspec_apply_partial" if is_partial and result.status != "success" else "openspec_apply"
    evidence_id = uuid4().hex
    await orch._add_layer_log(
        ticket_id, project_id, action=action, layer="spec",
        level="warning" if action.endswith("partial") else "info",
        detail={"change_id": change_id, "status": result.status, "rounds": result.rounds, "evidence_id": evidence_id,
                "files": list(files.keys())[:40], "message": (result.message or "")[:400]},
    )
    await orch.post_milestone_comment(
        ticket_id, project_id,
        f"📐 [规范层] **OpenSpec Apply "
        f"{'部分完成' if action.endswith('partial') else '完成'}** — "
        f"change `{change_id}`，写入 {len(files)} 个文件（{result.rounds} 轮）。",
    )
    logger.info("📐 OpenSpec Apply %s（ticket=%s, files=%d, status=%s）",
                "部分完成" if action.endswith("partial") else "成功",
                ticket_id[:12], len(files), result.status)

    notes = result.message or f"OpenSpec Apply {change_id}"
    return {
        "status": "success",
        "files": files,
        "dev_result": {"files": files, "notes": notes},
        "openspec_apply": {
            "evidence_id": evidence_id,
            "change_id": change_id,
            "status": result.status,
            "rounds": result.rounds,
            "files_count": len(files),
        },
        "estimated_hours": 4,
    }


class DevAgent(BaseAgent):

    action_classes = [WriteCodeAction, PlanCodeChangeAction, SelfTestAction, ReflectionAction,
                      require_action_class("write_html_prototype"),
                      require_action_class("ue_test_gen")]
    react_mode = ReactMode.SINGLE  # 自己控制流程，不用 BY_ORDER
    watch_actions = {"design_architecture"}

    @property
    def agent_type(self) -> str:
        return "DevAgent"

    async def execute(self, task_name: str, context: Dict[str, Any]) -> Dict[str, Any]:
        if task_name == "develop":
            return await self._do_develop(context)
        elif task_name == "rework":
            return await self._do_rework(context)
        elif task_name == "fix_issues":
            return await self._do_fix_issues(context)
        elif task_name == "run_engine_compile":
            return await self._do_run_engine_compile(context)
        elif task_name == "run_h5_typecheck":
            return await self._do_run_h5_typecheck(context)
        elif task_name == "generate_ue_tests":
            return await self._do_generate_ue_tests(context)
        elif task_name == "write_html_prototype":
            return await self._do_write_html_prototype(context)
        return await self._run_registered_action(task_name, context)

    async def _do_write_html_prototype(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """HTML 原型验证阶段：生成单文件 HTML 原型验证核心玩法循环。"""
        action = self.with_model(require_action("write_html_prototype"))
        result = await action.run(context)
        if result.success:
            return result.data or {"status": "success"}
        return {"status": "error", "message": result.message or "HTML 原型生成失败"}

    async def _do_generate_ue_tests(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """UE Automation 测试生成 —— 为本次改动的类补最小测试。

        永不返回失败：测试生成是增强不是门禁，它挂了不该让功能工单进不去
        （Action 内部已把所有失败路径收敛成 success + warnings）。
        编不过的生成结果会在 Action 里就地回滚，不会留到下游 engine_compile。
        """
        result = await self.with_model(require_action("ue_test_gen")).run(context)
        return result.to_dict()

    async def _do_run_engine_compile(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """UE 引擎编译验证（v0.18 Phase A）—— 调 UnrealBuildTool 编译项目。

        入参通过 context 透传：engine_path / uproject_path / target_name / platform / config。
        若 context 缺项，Action 会自动解析（resolve_project_engine + _infer_target_name）。
        """
        from plugins.registry import create_action
        action = create_action("ue_compile_check")
        if action is None:
            return {"status": "error", "error": "ue_compile_check 未注册（UE 插件未加载）"}
        result = await action.run(context)
        d = result.to_dict()
        # QA 日志闭环 Phase 2：持久化 compile_log，供 play_test 回溯整合编译表
        await self._persist_compile_log(context, d)
        # ActionResult.to_dict() 已经把 status / errors / warnings / products 都平铺好
        return d

    async def _persist_compile_log(self, context: Dict[str, Any], data: Dict[str, Any]) -> None:
        """把编译结构化结果写入 compile_log artifact（file 存储）。

        写入失败只 warning，不阻断编译流程本身（compile_log 是 play_test 报告
        的可选增强，读不到时 play_test 报告降级为仅试玩表）。
        """
        project_id = context.get("project_id", "")
        ticket_id = context.get("ticket_id", "")
        if not project_id or not ticket_id:
            logger.debug("compile_log 跳过：缺 project_id/ticket_id")
            return
        try:
            repo_path = git_manager.git_manager._repo_path(project_id)
            if not repo_path or not Path(repo_path).is_dir():
                logger.debug("compile_log 跳过：仓库路径无效")
                return
            from artifacts.store import ArtifactStore
            payload = {
                "status": data.get("status"),
                "exit_code": data.get("exit_code"),
                "duration_ms": data.get("duration_ms"),
                "command": data.get("command"),
                "errors": data.get("errors") or [],
                "warnings": data.get("warnings") or [],
                "summary": data.get("summary") or {},
            }
            await ArtifactStore().put(
                project_id=project_id,
                ticket_id=ticket_id,
                kind="compile_log",
                repo_path=str(repo_path),
                content=json.dumps(payload, ensure_ascii=False),
                filename="compile_log.json",
                name="引擎编译日志",
                produced_by="DevAgent.run_engine_compile",
            )
        except Exception as e:
            logger.warning("写 compile_log artifact 失败（忽略）: %s", e)

    async def _do_run_h5_typecheck(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Phaser 仓库 tsc --noEmit。缺实现走 error（orchestrator 会 blocked）。"""
        from plugins.registry import create_action
        action = create_action("h5_typecheck")
        if action is None:
            return {"status": "error", "error": "h5_typecheck 未注册（H5 插件未加载）"}
        ctx = dict(context)
        ctx.setdefault("agent_type", self.agent_type)
        t0 = time.monotonic()
        await self.emit_step(
            "H5 源码检查", ctx, phase="start",
            step_index=1, step_total=1,
        )
        result = await action.run(ctx)
        d = result.to_dict()
        dur = int((time.monotonic() - t0) * 1000)
        task_id = str(d.get("task_id") or "")
        if result.success or d.get("status") == "success":
            await self.emit_step(
                "H5 源码检查", ctx, phase="done",
                step_index=1, step_total=1, duration_ms=dur, task_id=task_id,
            )
        else:
            await self.emit_step(
                "H5 源码检查", ctx, phase="error",
                step_index=1, step_total=1, duration_ms=dur,
                reason=result.message or d.get("message") or "",
                task_id=task_id,
            )
        return d

    async def _run_scaffold(self, context: Dict[str, Any]) -> Dict[str, Any] | None:
        """脚手架工单走确定性骨架，绕开 existing_code 增量误判。

        仓库 clone 自带 README/.gitignore，加上第一轮降级留下的 index.html，
        会让 existing_code 恒非空 → 脚手架工单被判增量 → PlanCodeChange
        回退 WriteCode → _fallback「已有代码不许用降级模板」硬失败
        → development_failed 死循环（TK-20261110-48b6af 实测 344 次 LLM 调用）。

        识别命中则不经 LLM，直接产出真实可运行的 Vite+TS+Three.js 骨架；
        判不准 / SOP 开关关闭 / 任何异常 → 返回 None，完全回退原有分支。
        """
        sop_cfg = context.get("sop_config") or {}
        if sop_cfg.get("enable_scaffold_action") is False:
            return None
        try:
            from actions.scaffold_utils import is_scaffold_ticket
            if not await is_scaffold_ticket(context):
                return None
            from actions.scaffold_web import ScaffoldWebAction
            return (await ScaffoldWebAction().run(context)).to_dict()
        except Exception as e:
            logger.warning("脚手架路由异常，回退原路径: %s", e)
            return None

    async def _do_develop(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """开发：有 OpenSpec change/tasks 时强制走 Apply；否则 WriteCode / PlanCodeChange。"""
        existing_code = context.get("existing_code", {})
        step_total = 2

        # Superpowers 纪律注入（可选增强，项目装了 Pack 才激活）
        project_id = context.get("project_id", "")
        repo_path = context.get("repo_path", "")
        await self._inject_superpowers(context, project_id, repo_path)
        await self._ensure_h5_scaffold(context, repo_path)

        # 步骤 1：代码生成（OpenSpec Apply 优先）
        t0 = time.monotonic()
        await self.emit_step("代码生成", context, phase="start", step_index=1, step_total=step_total)
        apply_result = await self._run_openspec_apply(context)
        scaffold_result = await self._run_scaffold(context)
        if apply_result is not None:
            code_result = apply_result
            logger.info("📐 开发走 OpenSpec Apply（files=%d）", len(code_result.get("files") or {}))
        elif scaffold_result is not None:
            code_result = scaffold_result
            logger.info("🧩 开发走确定性脚手架（files=%d）", len(code_result.get("files") or {}))
        elif (retry_output := recheckable_candidate(context)) is not None:
            code_result = retry_output
            await self.emit_step("复验本工单上次生成的候选", context, phase="done",
                                 files=list(code_result["files"]), duration_ms=0)
        elif (existing_code or context.get("failure_type") == "development_failed" or
              {"platform:web", "category:game"} <= set(context.get("traits") or [])):
            logger.info("按文件规划实现和依赖，再生成完整代码")
            code_result = await self.run_action("plan_code_change", context)
        else:
            logger.info("📝 空项目，使用 WriteCode 全新生成")
            code_result = await self.run_action("write_code", context)

        # 「完成」必须有产出作证。原先这里无条件 emit done，于是 LLM 挂掉走降级模板、
        # 甚至零文件，时间轴照样打勾「✅ [1/2] 代码生成 124041ms」——
        # 用户看到的成功和系统实际做的事完全脱钩（TK-20260920-ce79a9）。
        # 现在三类情况一律记 error：Action 自己报错 / 零文件 / 只产出降级模板。
        code_files = list((code_result.get("files") or {}).keys())
        dev_notes = str((code_result.get("dev_result") or {}).get("notes", ""))
        code_dur = int((time.monotonic() - t0) * 1000)
        fail_reason = ""
        if code_result.get("status") == "error":
            fail_reason = code_result.get("message") or code_result.get("error") or "代码生成失败"
        elif not code_files:
            fail_reason = "未产出任何代码文件"
        # 不能用子串判断：TK-20261110-48b6af 的 PlanAndChange 明明产出 7 个真实骨架文件，
        # 只因 LLM 摘要写了「禁止降级占位」就被判「仅产出降级模板」→ development_failed
        # → fix_issues 反思重开发，而反思 prompt 反复强调别造空壳，下一轮摘要又写「降级」，
        # 于是同一误判逐轮复现。降级判定必须看「标记位置 + 实际产出」，不看措辞。
        elif dev_notes.startswith("[降级]") and len(code_files) <= 1:
            fail_reason = f"仅产出降级模板，非真实实现（{dev_notes[:80]}）"

        if fail_reason:
            logger.error("❌ 代码生成判失败: %s | files=%d", fail_reason, len(code_files))
            await self.emit_step("代码生成", context, phase="error", step_index=1, step_total=step_total,
                                 duration_ms=code_dur, files=code_files, reason=fail_reason)
            # OpenSpec Apply 的硬失败（缺 tasks.md / skill 未安装）重试也修不好，
            # 保持 status=error 让 orchestrator 转 blocked 等人工。
            # 其余（LLM 超时 / 零产出 / 降级模板）走 development_failed → fix_issues
            # 带反思重开发，累计超过 MAX_RETRIES 才 blocked 止损。
            hard_fail = bool(code_result.get("_openspec_apply_failed")
                             or code_result.get("_scaffold_failed"))
            return {
                "status": "error" if hard_fail else "development_failed",
                "message": fail_reason,
                "files": code_result.get("files") or {},
                "dev_result": code_result.get("dev_result") or {"files": {}, "notes": fail_reason},
                "openspec_apply": code_result.get("openspec_apply"),
                "code_gen_failure": {"reason": fail_reason, "file_count": len(code_files),
                                     "files": code_files[:20], "notes": dev_notes[:300]},
            }

        await self.emit_step("代码生成", context, phase="done", step_index=1, step_total=step_total,
                             duration_ms=code_dur, files=code_files)

        # 注入 files 到 context，供 SelfTest 使用
        files = code_result.get("files", {})
        context["_files"] = files
        context["dev_result"] = code_result.get("dev_result", {"files": files})

        # 步骤 2：自测
        t1 = time.monotonic()
        await self.emit_step("自测验证", context, phase="start", step_index=2, step_total=step_total)
        test_result = await self.run_action("self_test", context)
        st = test_result.get("self_test") or {}
        st_checks = st.get("checks") or []
        st_shots = [
            (s.get("url") if isinstance(s, dict) else str(s))
            for s in (st.get("screenshots") or [])
            if s
        ]
        st_files = list((test_result.get("files") or {}).keys())
        for sp in st_shots:
            if sp not in st_files:
                st_files.append(sp)
        st_lines = [st.get("summary") or ""]
        failed_checks = ([test_result.get("error") or test_result.get("message") or "未获得自测结果"]
                         if test_result.get("status") == "error" or not st else [])
        for ck in st_checks:
            if isinstance(ck, dict):
                mark = "✓" if ck.get("passed") else "✗"
                st_lines.append(f"  {mark} {ck.get('name', '?')}: {ck.get('detail', '')}")
                if not ck.get("passed") and ck.get("name") in ("语法检查", "代码非空", "磁盘落地", "入口依赖"):
                    failed_checks.append(f"{ck.get('name')}: {ck.get('detail', '')}")
        st_summary = "\n".join(x for x in st_lines if x).strip()
        st_dur = int((time.monotonic() - t1) * 1000)

        if failed_checks:
            fail_detail = "；".join(failed_checks)
            await self.emit_step("自测验证", context, phase="error", step_index=2, step_total=step_total,
                                 duration_ms=st_dur,
                                 files=st_files,
                                 reason=fail_detail,
                                 output_summary=st_summary)
            return {
                "status": "development_failed",
                "message": f"自测未通过（{fail_detail}）",
                "candidate_scope": delivery_scope(context),
                "files": files,
                "self_test": st,
                "dev_result": code_result.get("dev_result") or {"files": files, "notes": fail_detail},
                "code_gen_failure": {
                    "reason": f"自测未通过：{fail_detail}",
                    "file_count": len(files),
                    "files": list(files.keys())[:20],
                    "notes": st_summary[:300],
                },
            }

        await self.emit_step("自测验证", context, phase="done", step_index=2, step_total=step_total,
                             duration_ms=st_dur,
                             files=st_files,
                             output_summary=st_summary)

        # 合并结果
        result = {**code_result}
        result.setdefault("files", {}).update(test_result.get("files", {}))
        if test_result.get("_media_files"):
            result.setdefault("_media_files", {}).update(test_result["_media_files"])
        result["self_test"] = test_result.get("self_test", {})
        if "dev_result" not in result:
            result["dev_result"] = {"files": files, "notes": ""}
        result["estimated_hours"] = result.get("estimated_hours", 4)

        return result

    async def _run_openspec_apply(self, context: Dict[str, Any]):
        """有 OpenSpec change+tasks 时用 SkillRunner 跑 Apply；否则返回 None（走旧开发路径）。

        返回 dict（含 files / status）表示已接管开发；返回 None 表示未启用 Apply。
        """
        try:
            project_id = context.get("project_id", "")
            ticket_id = context.get("ticket_id", "")
            if not project_id or not ticket_id:
                return None

            from capability_check import (
                has_openspec, get_openspec_cli, _get_repo_path,
                ticket_has_tasks, ticket_has_change, _short_ticket_id,
            )
            repo_path = context.get("repo_path") or await _get_repo_path(project_id)
            if not repo_path or not await has_openspec(project_id, repo_path):
                return None
            # 本工单已有 OpenSpec change → 强制 Apply，禁止降级 WriteCode
            if not ticket_has_change(repo_path, ticket_id):
                logger.info("📐 OpenSpec Apply 跳过：本工单尚无 change（ticket=%s）", ticket_id[:12])
                return None
            if not ticket_has_tasks(repo_path, ticket_id):
                logger.warning("📐 OpenSpec change 存在但缺 tasks.md，拒绝降级 WriteCode（ticket=%s）",
                               ticket_id[:12])
                return {
                    "status": "error",
                    "_openspec_apply_failed": True,
                    "message": "OpenSpec Propose 尚未产出 tasks.md，无法 Apply。请先完成 Propose 四件套。",
                    "files": {},
                }

            from skills.executable_loader import load_executable_skill
            from skills.runner import SkillRunner
            skill = load_executable_skill("openspec-apply", repo_path=repo_path)
            if not skill:
                logger.warning("📐 openspec-apply skill 未找到，拒绝降级到 WriteCode")
                return {
                    "status": "error",
                    "_openspec_apply_failed": True,
                    "message": "项目已有 OpenSpec change，但 openspec-apply skill 未找到",
                    "files": {},
                }
            runner = self.with_model(SkillRunner(skill))
            if not await runner.is_available({"project_id": project_id, "repo_path": repo_path}):
                return None

            cli = get_openspec_cli()
            change_id = _short_ticket_id(ticket_id)
            if not cli or not change_id:
                return None

            # P2 拆主环：经 L0 叶子门面取单例，不再反向 import orchestrator。
            from runtime_facade import get_orchestrator
            orch = get_orchestrator()

            project_traits = []
            try:
                row = await project_repo.find_trait_column(database.db, project_id)
                if row and row.get("traits"):
                    project_traits = project_repo.decode_trait_json(row["traits"])
            except Exception:
                pass

            # 把反思/编译错误等注入 goal，便于 Apply 修回归
            extra_bits = []
            if context.get("reflection"):
                extra_bits.append(f"反思: {json.dumps(context['reflection'], ensure_ascii=False)[:400]}")
            if context.get("compile_errors"):
                extra_bits.append(f"编译错误: {json.dumps(context['compile_errors'], ensure_ascii=False)[:400]}")
            if context.get("test_issues"):
                extra_bits.append(f"测试问题: {json.dumps(context['test_issues'], ensure_ascii=False)[:300]}")

            run_ctx = {
                **context,
                "cli": cli, "change_id": change_id,
                "repo_path": repo_path, "project_id": project_id, "ticket_id": ticket_id,
                "project_traits": project_traits,
                "_skill_written_files": {},
            }
            if extra_bits:
                run_ctx["ticket_description"] = (
                    f"{context.get('ticket_description') or ''}\n" + "\n".join(extra_bits)
                )

            logger.info("📐 [规范层] OpenSpec Apply 启动: change=%s", change_id)
            await orch._add_layer_log(
                ticket_id, project_id, action="openspec_apply_started", layer="spec",
                detail={"change_id": change_id,
                        "message": f"OpenSpec Apply 已启动，按 tasks.md 落地实现（change `{change_id}`）…"},
            )
            await orch.post_milestone_comment(
                ticket_id, project_id,
                f"📐 [规范层] **OpenSpec Apply 已启动** — 按 `openspec/changes/{change_id}/tasks.md` "
                f"逐项实现（不再走通用 WriteCode）…",
            )

            async def on_tool(ev):
                with best_effort("OpenSpec apply tool progress"):
                    await self._emit_react_tool(
                        project_id, context.get("requirement_id"), ticket_id,
                        ev.tool, ev.args_hint, ev.duration_ms,
                        output_summary=(ev.result or "")[:500], summary=ev.summary or "",
                    )

            result = await runner.execute(run_ctx, on_tool=on_tool)
            files = dict(run_ctx.get("_skill_written_files") or {})
            # 确保 tasks.md 最新内容进 commit（若磁盘有而 tracker 漏了）
            try:
                from capability_check import get_ticket_tasks_path
                tp = get_ticket_tasks_path(repo_path, ticket_id)
                if tp.is_file():
                    rel = tp.relative_to(Path(repo_path)).as_posix()
                    files.setdefault(rel, tp.read_text(encoding="utf-8", errors="replace"))
            except (OSError, ValueError):
                pass

            return await _finish_openspec_apply(orch, project_id, ticket_id, change_id, result, files)
        except Exception as e:
            logger.warning("_run_openspec_apply 异常: %s", e, exc_info=True)
            return {
                "status": "error",
                "_openspec_apply_failed": True,
                "message": f"OpenSpec Apply 异常: {e}",
                "files": {},
            }

    async def _do_rework(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """返工（Reflexion）：先反思失败根因 → 再按反思策略重开发"""
        context["failure_type"] = "acceptance_rejected"
        return await self._do_retry_with_reflection(context)

    async def _do_fix_issues(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """失败修复（Reflexion）：先识别是什么类型的失败，再反思根因 → 按策略重开发。

        v0.18 Phase D：支持 engine_compile_failed 场景 —— 从最近一条 reject 日志读
        结构化编译 errors，注入 context 供 reflect + write_code 用。
        """

        ticket_id = context.get("ticket_id")
        failure_type = "testing_failed"   # 默认兜底

        if ticket_id:
            from plugins.registry import enrich_plugin_fix_context, is_plugin_failure_type

            # 关键：orchestrator 在调 agent.execute("fix_issues") 前已经把数据库 tickets.status
            # 改成了 `development_in_progress`！所以必须优先读 context["trigger_status"]，
            # 兜底再查最近一条 reject 日志的 to_status，最后才看 tickets.status。
            cur_status = str(context.get("trigger_status") or "")
            if not cur_status or stage_is_running(cur_status):
                last_rej = await database.db.fetch_one(
                    """SELECT to_status FROM ticket_logs
                       WHERE ticket_id = ? AND action = 'reject'
                       ORDER BY created_at DESC LIMIT 1""",
                    (ticket_id,),
                )
                if last_rej and last_rej.get("to_status"):
                    cur_status = str(last_rej["to_status"])
            if not cur_status:
                cur = await database.db.fetch_one("SELECT status FROM tickets WHERE id = ?", (ticket_id,))
                cur_status = (cur or {}).get("status") or ""

            if is_plugin_failure_type(cur_status):
                failure_type = cur_status
            elif cur_status == "development_failed":
                # 代码生成本身没产出有效代码（LLM 超时 / 零文件 / 只有降级模板）
                failure_type = "development_failed"
            elif cur_status == "testing_failed":
                failure_type = "testing_failed"
            elif cur_status == "acceptance_rejected":
                failure_type = "acceptance_rejected"

            # 插件级失败上下文提取（plugins/<id>/reflection.py）
            if is_plugin_failure_type(failure_type):
                log = await log_repo.latest_rejection(database.db, ticket_id)
                t_row = await database.db.fetch_one(
                    "SELECT result FROM tickets WHERE id = ?", (ticket_id,)
                )
                if t_row and t_row.get("result"):
                    context["_ticket_result_json"] = t_row["result"]
                det: Dict[str, Any] = {}
                if log and log.get("detail"):
                    try:
                        parsed = json.loads(log["detail"])
                        if isinstance(parsed, dict):
                            det = parsed
                    except Exception as e:
                        logger.warning("解析插件失败 detail 异常: %s", e)
                try:
                    enrich_plugin_fix_context(failure_type, det, context)
                    logger.info(
                        "🔌 fix_issues 插件接管 %s context: %d errors",
                        failure_type, len(context.get("compile_errors") or []),
                    )
                except Exception as e:
                    logger.warning("插件 enrich_fix_context 异常: %s", e)
                context.pop("_ticket_result_json", None)

            # 代码生成失败：从最近一条 reject 日志读失败原因，注入反思
            if failure_type == "development_failed":
                log = await log_repo.latest_rejection(database.db, ticket_id)
                if log and log.get("detail"):
                    try:
                        det = json.loads(log["detail"])
                        context["code_gen_failure"] = {
                            "reason": det.get("reason") or "",
                            "file_count": det.get("file_count", 0),
                            "notes": det.get("notes") or "",
                        }
                        logger.info("🔧 fix_issues 接到代码生成失败 context: %s",
                                    str(det.get("reason"))[:120])
                    except Exception as e:
                        logger.warning("解析代码生成失败 detail 异常: %s", e)

            # 编辑器现场查询，不是失败信号格式化。诊断字段已由插件 enrich 写入。
            if failure_type == "play_test_failed" and context.get("ucp_available"):
                try:
                    from plugins.registry import require_action
                    ucp_result = await require_action("ue_editor_control").run({
                        "op": "get_actors",
                        "project_id": context.get("project_id"),
                    })
                    if ucp_result.success:
                        actors = ucp_result.data.get("result", [])
                        context["editor_state"] = {
                            "actors": actors[:50],
                            "actor_count": len(actors),
                        }
                        logger.info("🎮 UCP editor_state 注入: %d actors", len(actors))
                except Exception as e:
                    logger.debug("UCP editor_state 查询失败（非致命）: %s", e)

        context["failure_type"] = failure_type
        return await self._do_retry_with_reflection(context)

    async def _do_retry_with_reflection(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """通用重试流程：拉历次反思 → 反思当次失败 → 注入 context → 重开发"""
        step_total = 3

        # 步骤 1：拉取重试上下文
        t0 = time.monotonic()
        await self.emit_step("拉取重试上下文", context, phase="start", step_index=1, step_total=step_total)
        await self._enrich_retry_context(context)
        await self.emit_step("拉取重试上下文", context, phase="done", step_index=1, step_total=step_total,
                             duration_ms=int((time.monotonic() - t0) * 1000))

        # 2. SOP config 允许关掉反思做 A/B
        sop_cfg = context.get("sop_config") or {}
        enable_reflection = sop_cfg.get("enable_reflection", True)

        # 若插件确定性快修器已能 100% 解决本次编译/类型错误，直接跳过 120s 的 LLM 反思，秒进 _do_develop
        skip_llm_reflection = False
        try:
            from plugins.registry import apply_plugin_deterministic_fixes
            ft_cur = context.get("failure_type") or ""
            errs_cur = context.get("compile_errors") or []
            if ft_cur and errs_cur:
                auto_fixed = apply_plugin_deterministic_fixes(
                    ft_cur,
                    context.get("repo_path") or "",
                    errs_cur,
                    context.get("existing_code") or {},
                )
                err_files = {
                    (e.get("file") or "").replace("\\", "/").lstrip("./")
                    for e in errs_cur if e.get("file")
                }
                if err_files and err_files.issubset(set(auto_fixed.keys())):
                    skip_llm_reflection = True
                    logger.info("⚡ 插件确定性自愈已覆盖全部报错文件 %s，跳过 LLM 反思直接修复", list(err_files))
        except Exception:
            pass

        reflection = None
        if enable_reflection and self.has_action("reflect") and not skip_llm_reflection:
            # 步骤 2：反思根因
            t1 = time.monotonic()
            await self.emit_step("反思失败根因", context, phase="start", step_index=2, step_total=step_total)
            refl_result = await self.run_action("reflect", context)
            reflection = refl_result.get("reflection") or {}
            reflection["retry_count"] = context.get("retry_count", 1)
            context["reflection"] = reflection
            refl_summary_lines = [
                f"根因：{reflection.get('root_cause') or '(无)'}",
                f"下一步策略：{reflection.get('next_strategy') or '(无)'}",
                f"置信度：{reflection.get('confidence', '?')}",
            ]
            await self.emit_step("反思失败根因", context, phase="done", step_index=2, step_total=step_total,
                                 duration_ms=int((time.monotonic() - t1) * 1000),
                                 output_summary="\n".join(refl_summary_lines))
            logger.info(
                "🔍 Reflection 已注入（retry=%d, confidence=%.2f）",
                reflection["retry_count"],
                float(reflection.get("confidence", 0.0) or 0.0),
            )
        else:
            # 降级到旧逻辑：把失败信号拼到 ticket_description
            ft = context.get("failure_type")
            if ft == "acceptance_rejected":
                rr = context.get("rejection_reason", "")
                if rr:
                    context["ticket_description"] = (
                        f"{context.get('ticket_description', '')} [返工原因] {rr}"
                    )
            elif context.get("compile_errors"):
                errs = context.get("compile_errors") or []
                brief = "; ".join(
                    f"{e.get('file', '?')}:{e.get('line', '?')} {e.get('code', '')} {(e.get('msg') or '')[:80]}"
                    for e in errs[:5]
                )
                context["ticket_description"] = (
                    f"{context.get('ticket_description', '')} [编译/门禁错误] {brief}"
                )
            else:
                ti = context.get("test_issues", [])
                if ti:
                    context["ticket_description"] = (
                        f"{context.get('ticket_description', '')} "
                        f"[测试问题] {json.dumps(ti, ensure_ascii=False)}"
                    )

        # 步骤 3：重新开发
        await self.emit_step("重新开发", context, phase="start", step_index=3, step_total=step_total)
        t2 = time.monotonic()
        result = await self._do_develop(context)
        re_files = list((result.get("files") or {}).keys())
        re_ok = result.get("status") not in ("error", "development_failed")
        await self.emit_step(
            "重新开发", context,
            phase="done" if re_ok else "error",
            step_index=3, step_total=step_total,
            duration_ms=int((time.monotonic() - t2) * 1000),
            files=re_files,
            reason="" if re_ok else (result.get("message") or "重新开发未通过"),
        )

        # 4. 带出反思，供 orchestrator 写入 ticket_logs
        if reflection:
            result["last_reflection"] = reflection
        return result

    async def _enrich_retry_context(self, context: Dict[str, Any]):
        """从 DB 拉取重试所需上下文：retry_count + previous_reflections + previous_code"""

        ticket_id = context.get("ticket_id")
        if not ticket_id:
            context.setdefault("retry_count", 1)
            context.setdefault("previous_reflections", [])
            context.setdefault("previous_code", context.get("existing_code") or {})
            return

        # 重试次数：历史上这个工单被 reject 过几次，本次就是第 N+1 次
        try:
            row = await database.db.fetch_one(
                "SELECT COUNT(*) AS c FROM ticket_logs WHERE ticket_id = ? AND action = 'reject'",
                (ticket_id,),
            )
            context["retry_count"] = (row["c"] if row else 0) + 1
        except Exception as e:
            logger.warning("查询 retry_count 失败: %s", e)
            context["retry_count"] = 1

        # 历次反思（按时间正序，最多 3 条）
        try:
            refl_logs = await database.db.fetch_all(
                """SELECT detail FROM ticket_logs
                   WHERE ticket_id = ? AND action = 'reflection'
                   ORDER BY created_at DESC LIMIT 3""",
                (ticket_id,),
            )
            prevs = []
            for log in reversed(refl_logs):  # DB 降序 → 反转成时间正序
                try:
                    parsed = json.loads(log["detail"])
                    # detail 里可能直接是 reflection dict，也可能包了一层
                    refl = parsed.get("reflection", parsed) if isinstance(parsed, dict) else {}
                    if refl:
                        prevs.append(refl)
                except (AttributeError, TypeError, ValueError):
                    pass
            context["previous_reflections"] = prevs
        except Exception as e:
            logger.warning("查询 previous_reflections 失败: %s", e)
            context["previous_reflections"] = []

        # 上次代码（简化：用 existing_code；完整实现应该从 feat 分支 git read）
        context["previous_code"] = context.get("existing_code") or {}

        # Failure Library：跨工单相似失败（供 ReflectionAction 参考，避免重复踩坑）
        try:
            from failure_library import failure_library
            context["similar_failures"] = await failure_library.search_similar(
                agent_type=self.agent_type,
                failure_type=context.get("failure_type", "acceptance_rejected"),
                ticket_description=context.get("ticket_description", "") or "",
                module=context.get("module"),
                project_id=context.get("project_id"),
                current_ticket_id=ticket_id,
                limit=3,
            )
            if context["similar_failures"]:
                logger.info("🔎 查到 %d 条跨工单相似失败", len(context["similar_failures"]))
        except Exception as e:
            logger.warning("查询 similar_failures 失败: %s", e)
            context["similar_failures"] = []

        # 知识库 FAQ / 手册：报错后先查，再反思（与 failure_cases 互补）
        try:
            from actions.chat.search_knowledge import lookup_error_playbook
            err_blob = " ".join(str(x) for x in (
                context.get("failure_type"),
                context.get("rejection_reason"),
                " ".join(context.get("test_issues") or []),
                context.get("ticket_description") or "",
            ) if x)
            context["error_playbooks"] = await lookup_error_playbook(
                err_blob,
                context.get("project_id"),
                extra=context.get("failure_type") or "",
            )
            if context["error_playbooks"]:
                logger.info("🔎 重试知识库命中 %d 条", len(context["error_playbooks"]))
        except Exception as e:
            logger.warning("查询 error_playbooks 失败: %s", e)
            context["error_playbooks"] = []

    async def _ensure_h5_scaffold(self, context: Dict[str, Any], repo_path: str) -> None:
        """空 Phaser 仓库先落 Vite 脚手架，再让 WriteCode 改场景。"""
        if not repo_path:
            return
        traits = context.get("traits") or context.get("project_traits") or []
        if "framework:phaser" not in traits:
            return
        if (Path(repo_path) / "package.json").exists():
            return
        project_name = (
            context.get("project_name")
            or context.get("name")
            or Path(repo_path).name
            or "h5-game"
        )
        result = await require_action("instantiate_h5_template").run({
            "target_dir": repo_path,
            "project_name": project_name,
            "allow_overwrite": False,
        })
        if result.success:
            logger.info("🧩 空 Phaser 仓库已实例化脚手架: %s", result.message)
        else:
            logger.warning("H5 脚手架跳过: %s", result.message)

    # ──────────────────────────────────────────────────────────────
    # Superpowers 纪律注入
    # ──────────────────────────────────────────────────────────────

    # 开发阶段注入的核心 Skill 列表（按重要性排序，控制 token 量）
    _SUPERPOWERS_DEV_SKILLS = [
        "using-superpowers",           # 铁律总纲（最重要）
        "test-driven-development",     # TDD 铁律
        "systematic-debugging",        # 根因分析
        "verification-before-completion",  # 完成前必须验证
    ]

    async def _inject_superpowers(
        self,
        context: Dict[str, Any],
        project_id: str,
        repo_path: str,
    ) -> None:
        """
        检测项目是否安装了 Superpowers Pack，有则把核心 Skill 注入 context['superpowers_context']。
        Actions（如 WriteCodeAction）读取该字段追加到 instruction 中。
        无 Pack 时静默跳过，不影响原有执行路径。
        """
        if not repo_path:
            return
        try:
            from capability_check import has_superpowers, load_superpowers_skills
            if not await has_superpowers(project_id, repo_path):
                return

            sp_content = load_superpowers_skills(repo_path, self._SUPERPOWERS_DEV_SKILLS)
            if not sp_content:
                return

            context["superpowers_context"] = sp_content
            logger.info("⚡ Superpowers 纪律已注入 DevAgent（%d chars）", len(sp_content))

            # 写时间轴日志（layer=discipline）
            ticket_id = context.get("ticket_id", "")
            if ticket_id:
                with best_effort("development skill log"):
                    await database.db.insert("ticket_logs", {
                        "id": utils.generate_id("LOG"),
                        "ticket_id": ticket_id,
                        "project_id": project_id,
                        "agent_type": "discipline",
                        "action": "superpowers_skill",
                        "detail": _json.dumps({
                            "skills": self._SUPERPOWERS_DEV_SKILLS,
                            "pack": "superpowers",
                            "chars": len(sp_content),
                        }, ensure_ascii=False),
                        "level": "info",
                        "layer": "discipline",
                        "created_at": utils.now_iso(),
                    })
        except Exception as e:
            logger.debug("_inject_superpowers 失败（忽略）: %s", e)
