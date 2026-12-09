"""
Action: 规划代码变更（移植自 MetaGPT WriteCodePlanAndChange 思想）
先规划要改哪些文件、每个文件改什么，再逐个精准修改
解决"每次全文件重写"的根本问题
"""
import json
import logging
import posixpath
import re
from pathlib import Path
from typing import Any, Dict, List
from pydantic import BaseModel, Field, field_validator
from actions.base import ActionBase, ActionResult
from actions.action_node import ActionNode
from actions.candidate_tree import candidate_path
from content_sanitizer import find_content_defects, strip_code_fences

logger = logging.getLogger("action.plan_code_change")


def _peer_interfaces(path, source, candidates, repo_path):
    """Supply actual public TS/JS declarations for relative imports in edited files."""
    if not path.endswith((".ts", ".tsx", ".js", ".jsx", ".mjs")):
        return ""
    refs = dict.fromkeys(re.findall(r"""\b(?:from\s*|import\s*)['"](\.[^'"]+)['"]""", source))
    blocks = []
    for ref in list(refs)[:12]:
        rel = posixpath.normpath(posixpath.join(posixpath.dirname(path), ref))
        try:
            rel = candidate_path(rel)
        except ValueError:
            continue
        for key in ([rel] if Path(rel).suffix else [rel + s for s in (".ts", ".tsx", ".js", "/index.ts", "/index.js")]):
            body = candidates.get(key)
            if body is None and repo_path:
                src = Path(repo_path).resolve() / key
                if src == src.resolve() and src.is_file() and src.stat().st_size <= 200_000:
                    body = src.read_text(encoding="utf-8", errors="replace")
            if body is None:
                continue
            # Keep nested interface fields (e.g. Race.car.x). Omit function bodies.
            declarations = []
            lines = iter(body.splitlines())
            for line in lines:
                if not line.startswith("export "):
                    continue
                declarations.append(line)
                if line.startswith("export interface ") and line.rstrip().endswith("{"):
                    for field in lines:
                        declarations.append(field)
                        if field.startswith("}"):
                            break
            if declarations:
                blocks.append(key + ":\n" + "\n".join(declarations)[:4500])
            break
    if not blocks:
        return ""
    return "\n\n实际依赖模块的公开声明（只使用这些导出、字段和调用签名；不需要调用文件工具）：\n" + "\n".join(blocks)[:7000]


def _coerce_file_entries(v: Any, detail_key: str) -> Any:
    """把 LLM 常见的几种写法统一成 [{path, <detail_key>}]。

    LLM 经常无视 schema 直接回字符串数组 `["gallery.js", "post.js"]`，
    或用 `reason / description / responsibility / summary / detail` 代替 `changes / purpose`。
    Pydantic 一报 ValidationError，ActionNode 就走宽松解析 → 整个 plan 退化，
    最终零文件 → 回退 WriteCode → 降级模板。一次格式不合规拖垮整条链
    （TK-20260920-ce79a9）。这里直接兼容，别为了 schema 洁癖丢掉可用信息。
    """
    if not isinstance(v, list):
        return v
    out = []
    for item in v:
        if isinstance(item, str):
            out.append({"path": item, detail_key: ""})
        elif isinstance(item, dict):
            # 有的模型用 file/filename/name 当 key
            if "path" not in item:
                for alt in ("file", "filename", "name", "file_path", "target"):
                    if isinstance(item.get(alt), str):
                        item = {**item, "path": item[alt]}
                        break
            # 有的模型用 reason/description/responsibility/detail/action/what 代替 changes/purpose，或者把 changes 写成 list[str]
            cur_val = item.get(detail_key)
            if isinstance(cur_val, list):
                item = {**item, detail_key: "; ".join(str(x) for x in cur_val if x)}
            elif cur_val is not None and not isinstance(cur_val, str):
                item = {**item, detail_key: str(cur_val)}
            elif not cur_val:
                for d_alt in ("changes", "purpose", "reason", "description", "responsibility",
                              "detail", "action", "what", "summary", "modification", "fix"):
                    val = item.get(d_alt)
                    if isinstance(val, str) and val.strip():
                        item = {**item, detail_key: val.strip()}
                        break
                    if isinstance(val, list) and val:
                        item = {**item, detail_key: "; ".join(str(x) for x in val)}
                        break
            out.append(item)
        else:
            out.append({"path": str(item), detail_key: ""})
    return out


class CodeChangePlan(BaseModel):
    """代码变更计划 Schema"""
    files_to_create: List[Dict] = Field(default_factory=list,
        description="需要新建的文件 [{path: str, purpose: str}]")
    files_to_modify: List[Dict] = Field(default_factory=list,
        description="需要修改的已有文件 [{path: str, changes: str}]")
    files_unchanged: List[str] = Field(default_factory=list,
        description="不需要改动的文件路径")
    summary: str = ""

    @field_validator("files_to_create", mode="before")
    @classmethod
    def _fix_create(cls, v):
        return _coerce_file_entries(v, "purpose")

    @field_validator("files_to_modify", mode="before")
    @classmethod
    def _fix_modify(cls, v):
        return _coerce_file_entries(v, "changes")

    @field_validator("files_unchanged", mode="before")
    @classmethod
    def _fix_unchanged(cls, v):
        """反过来：这里要的是字符串，LLM 却可能给 [{path: ...}]。"""
        if not isinstance(v, list):
            return v
        return [
            (item.get("path") or item.get("file") or "") if isinstance(item, dict) else str(item)
            for item in v
        ]


class PlanCodeChangeAction(ActionBase):

    @property
    def name(self) -> str:
        return "plan_code_change"

    @property
    def description(self) -> str:
        return "先规划变更范围再逐文件修改（精准增量，不全文件重写）"

    async def run(self, context: Dict[str, Any]) -> ActionResult:
        ticket_title = context.get("ticket_title", "")
        ticket_description = context.get("ticket_description", "")
        architecture = context.get("architecture", {})
        existing_files = context.get("existing_files", [])
        existing_code = context.get("existing_code", {})

        # Reflexion：重试场景有 reflection，注入到 prompt
        reflection = context.get("reflection")
        retry_count = int(context.get("retry_count") or 1)
        reflection_block = _format_reflection_block(reflection, retry_count) if reflection else ""

        # Insight 主动注入：历史经验
        prior_insights = context.get("prior_insights", "")

        direct = await self._repair_compiler_errors(context, existing_code, existing_files, reflection_block)
        if direct is not None:
            return direct

        # --- Phase 1: 规划变更 ---
        plan = await self._plan(ticket_title, ticket_description, architecture,
                                existing_files, existing_code, reflection_block,
                                prior_insights)

        if not plan or (not plan.files_to_create and not plan.files_to_modify):
            if plan and plan.files_unchanged and existing_code:
                reason = "开发计划没有代码变更；仓库已有文件不能算作本次开发产物"
                return ActionResult(success=False, message=reason, error=reason)
            # 规划失败，回退到普通写代码
            logger.warning("变更规划为空，回退到全文件生成")
            from actions.write_code import WriteCodeAction
            return await self.with_model(WriteCodeAction()).run(context)

        logger.info("📋 变更规划: 新建 %d, 修改 %d, 不变 %d",
                     len(plan.files_to_create), len(plan.files_to_modify), len(plan.files_unchanged))

        try:
            all_files = await self._apply_plan(context, plan, existing_code, reflection)
        except ValueError as exc:
            return ActionResult(success=False, message=str(exc), error=str(exc))

        if not all_files:
            if context.get("compile_errors"):
                logger.error("❌ 编译错误直达快通道未能产出有效修改，拒绝回退到 WriteCodeAction 全仓重写！")
                return ActionResult(
                    success=False,
                    data={"dev_result": {"files": {}, "notes": "编译错误自动修复未产出有效变更"}},
                    files={},
                    error="编译错误自动修复未产出有效变更",
                )
            reason = "规划执行后没有文件变更；未生成可交付的代码"
            return ActionResult(success=False, message=reason, error=reason)

        return ActionResult(
            success=True,
            data={
                "dev_result": {
                    "files": all_files,
                    "notes": f"[PlanAndChange] {plan.summary}",
                    "plan": plan.model_dump(),
                },
                "estimated_hours": 4,
            },
            files=all_files,
        )

    async def _repair_compiler_errors(self, context, existing_code, existing_files, reflection_block):
        ticket_title = context.get("ticket_title", "")
        # --- Phase 0: 插件级确定性自愈 + 编译错误直达快通道 ---
        repo_path = context.get("repo_path") or ""
        failure_type = context.get("failure_type") or ""
        compile_errors = context.get("compile_errors") or []
        compile_hints = context.get("compile_hints") or []

        auto_fixed_files: Dict[str, str] = {}
        if failure_type and repo_path:
            try:
                from plugins.registry import apply_plugin_deterministic_fixes
                auto_fixed_files = apply_plugin_deterministic_fixes(
                    failure_type, repo_path, compile_errors, existing_code
                )
            except Exception as e:
                logger.debug("插件确定性自愈跳过: %s", e)

        # 若是编译/类型检查报错（精确到了具体文件路径和行号），直接定位报错文件修复，
        # 不再调 _plan 全量规划 6-7 个无关脚本（省掉 80s 规划 + N×150s 无关文件重写）
        error_by_file: Dict[str, List[str]] = {}
        for err in compile_errors:
            fp = (err.get("file") or "").replace("\\", "/").lstrip("./")
            if not fp or fp.startswith(("node_modules/", "dist/")):
                continue
            line_no = err.get("line", "?")
            col_no = err.get("column", "?")
            code_str = err.get("code", "")
            msg_str = err.get("msg", "")
            error_by_file.setdefault(fp, []).append(
                f"第 {line_no}:{col_no} 行 [{code_str}]: {msg_str}"
            )

        if error_by_file:
            # 过滤掉已被插件确定性修完且无其它错误的场景：若全部报错文件都已被确定性修好，直接返回！
            remaining_files = {
                fp: errs for fp, errs in error_by_file.items()
                if fp not in auto_fixed_files
            }
            if auto_fixed_files and not remaining_files:
                logger.info(
                    "⚡ 插件确定性快修已完成全部 %d 个报错文件修复，耗时 0 LLM token: %s",
                    len(auto_fixed_files), list(auto_fixed_files.keys()),
                )
                return ActionResult(
                    success=True,
                    data={
                        "dev_result": {
                            "files": auto_fixed_files,
                            "notes": f"[PluginAutoFix] 已按编译错误确定性修复 {', '.join(auto_fixed_files.keys())}",
                        },
                        "estimated_hours": 1,
                    },
                    files=auto_fixed_files,
                )

            logger.info("🎯 编译错误直达快通道：仅针对 %d 个报错文件执行精准修复: %s",
                        len(error_by_file), list(error_by_file.keys()))
            all_files = dict(auto_fixed_files)
            hints_text = ("\n\n## 领域修复提示\n" + "\n".join(f"- {h}" for h in compile_hints)) if compile_hints else ""
            repo_files_summary = "\n".join(f"  - `{p}`" for p in sorted(existing_files)[:60] if not p.startswith("docs/"))
            for fp, err_lines in error_by_file.items():
                if fp in all_files:
                    continue
                real_path = self._resolve_path(fp, (*existing_files, *existing_code)) or fp
                # 优先从仓库磁盘读取完整未截断文件（existing_code 对 >15000 字符的文件被 memory.py 截断过）
                orig = None
                if repo_path:
                    cand = Path(repo_path) / real_path
                    if cand.is_file():
                        try:
                            orig = cand.read_text(encoding="utf-8", errors="replace")
                        except OSError:
                            logger.debug("读取完整源码失败: %s", cand, exc_info=True)
                if orig is None:
                    orig = existing_code.get(real_path)
                if orig is None:
                    continue
                specific_instructions = (
                    "请精准修复以下编译器报错（严禁改动其它无关逻辑）：\n"
                    + "\n".join(f"  - {line}" for line in err_lines)
                    + hints_text
                    + (
                        f"\n\n## 仓库真实存在的文件列表（处理 TS2307 Cannot find module 时，严禁 import 以下列表之外的本地路径！）\n{repo_files_summary}"
                        if repo_files_summary else ""
                    )
                )
                if reflection_block:
                    specific_instructions += "\n" + reflection_block
                specific_instructions += _peer_interfaces(real_path, orig, {**existing_code, **all_files}, repo_path)
                modified = await self._modify_file(real_path, orig, specific_instructions, ticket_title)
                if modified and modified.strip() != orig.strip():
                    all_files[real_path] = modified
                elif modified:
                    logger.warning("⚠️ _modify_file(%s) 返回内容与原文件完全一致（未生效），交由后续验证处理", real_path)

            if all_files:
                return ActionResult(
                    success=True,
                    data={
                        "dev_result": {
                            "files": all_files,
                            "notes": f"[DirectErrorFix] 精准修复报错文件: {', '.join(all_files.keys())}",
                        },
                        "estimated_hours": 1,
                    },
                    files=all_files,
                )
        return None

    async def _apply_plan(self, context, plan, existing_code, reflection):
        ticket_title = context.get("ticket_title", "")
        ticket_description = context.get("ticket_description", "")
        ticket_description += "\n同一交付内的文件约定（必须使用这些路径和调用接口）：\n" + json.dumps(
            plan.model_dump(), ensure_ascii=False)[:5500]
        # --- Phase 2: 逐文件执行 ---
        all_files = {}
        repo_path = context.get("repo_path") or ""

        # 新建文件
        for f in plan.files_to_create:
            if isinstance(f, str):
                path, purpose = f, ""
            else:
                path = f.get("path", "") if isinstance(f, dict) else str(f)
                raw_purp = f.get("purpose", "") if isinstance(f, dict) else ""
                purpose = "; ".join(str(x) for x in raw_purp) if isinstance(raw_purp, list) else str(raw_purp or "")
            if path:
                path = candidate_path(path.removeprefix("./"))
                content = await self._generate_file(path, purpose, ticket_title, ticket_description, {**existing_code, **all_files})
                if not content:
                    raise ValueError(f"规划的新文件未生成：{path}")
                all_files[path] = content

        # 修改已有文件
        skipped_modify = []
        fallback_instructions = ""
        if reflection and isinstance(reflection, dict):
            sc = reflection.get("specific_changes") or []
            if sc:
                fallback_instructions = "按反思要求修改：\n" + "\n".join(f"- {x}" for x in sc)
            elif reflection.get("strategy_change"):
                fallback_instructions = str(reflection.get("strategy_change"))

        for f in plan.files_to_modify:
            if isinstance(f, str):
                path, changes = f, ""
            else:
                path = f.get("path", "") if isinstance(f, dict) else str(f)
                raw_chg = f.get("changes", "") if isinstance(f, dict) else ""
                changes = "; ".join(str(x) for x in raw_chg) if isinstance(raw_chg, list) else str(raw_chg or "")
            if not path:
                continue
            path = candidate_path(path.removeprefix("./"))
            if not changes.strip():
                changes = fallback_instructions or f"完成任务「{ticket_title}」对该文件的增量要求"
            real_path = self._resolve_path(path, (*(context.get("existing_files") or ()), *existing_code)) or path
            orig_content = None
            if repo_path and real_path:
                cand = Path(repo_path).resolve() / candidate_path(real_path)
                if cand.resolve() != cand:
                    raise ValueError(f"拒绝读取重定向的仓库路径：{real_path}")
                if cand.is_file():
                    try:
                        orig_content = cand.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        logger.debug("读取完整源码失败: %s", cand, exc_info=True)
            if orig_content is None and real_path:
                orig_content = existing_code.get(real_path)
            if orig_content is not None and real_path:
                peer_info = _peer_interfaces(real_path, orig_content, {**existing_code, **all_files}, repo_path)
                modified = await self._modify_file(real_path, orig_content, changes +
                    "\n\n工单范围与文件接口约定：\n" + ticket_description[:8500] + peer_info, ticket_title)
                if not modified:
                    skipped_modify.append(path)
                elif modified != orig_content:
                    all_files[real_path] = modified
            else:
                # 仓库磁盘上也没有 → LLM 把待新建文件误放进了 files_to_modify，按新建生成
                norm_p = path.replace("\\", "/").lstrip("./")
                generated = await self._generate_file(norm_p, changes, ticket_title, ticket_description, {**existing_code, **all_files})
                if generated:
                    all_files[norm_p] = generated
                else:
                    skipped_modify.append(path)

        if skipped_modify:
            raise ValueError("规划的文件未生成：" + "、".join(skipped_modify[:5]))

        return all_files

    @staticmethod
    def _resolve_path(path: str, existing_code) -> str:
        """把 LLM 给的路径对到仓库里真实存在的文件；对不上返回 ""。

        依次尝试：原样 → 归一化斜杠 → 忽略大小写 → 按文件名唯一匹配。
        最后一条只在**全仓库该文件名唯一**时才认，避免把 a/util.js 改成 b/util.js。
        """
        if not path:
            return ""
        if path in existing_code:
            return path
        norm = path.replace("\\", "/").lstrip("./")
        table = {p.replace("\\", "/").lstrip("./"): p for p in existing_code}
        if norm in table:
            return table[norm]
        lower = {k.lower(): v for k, v in table.items()}
        if norm.lower() in lower:
            return lower[norm.lower()]
        # A fully specified path must never silently refer to a different directory.
        if "/" in norm:
            return ""
        base = norm.lower()
        hits = [orig for k, orig in table.items() if k.rsplit("/", 1)[-1].lower() == base]
        return hits[0] if len(hits) == 1 else ""

    async def _plan(self, title, description, architecture, existing_files,
                    existing_code, reflection_block: str = "",
                    prior_insights: str = "") -> CodeChangePlan:
        """Phase 1: 规划要改哪些文件"""
        code_files = [f for f in existing_files if not f.startswith(("docs/", "tests/", ".git", "build/"))]

        # 精简架构
        arch_summary = ""
        if architecture:
            arch = architecture.get("architecture", architecture)
            arch_summary = json.dumps({k: arch[k] for k in ("architecture_type", "tech_stack", "module_design") if k in arch}, ensure_ascii=False)[:800]

        insights_block = f"\n{prior_insights}\n" if prior_insights else ""

        req_context = f"""## 任务: {title}
{description}

## 架构: {arch_summary}
{insights_block}{reflection_block}
## 项目已有文件
{chr(10).join(f'  - {f}' for f in code_files[:20]) or '  (空项目)'}

根据任务需求，规划代码变更方案：哪些文件要新建、哪些要修改、哪些不动。
先列共享核心，再列平台入口和测试。按可独立实现的小模块规划，在 purpose 中写明跨文件引用的准确路径、导出名、函数参数和启动方式。
目标是覆盖需求的最小可运行版本。不要增加无关依赖、调试后台或大型框架；单个模块过长时按职责拆开。
以提供的清单为准，不要检查命令行工具的当前目录。"""

        node = ActionNode(
            key="plan_code_change",
            expected_type=CodeChangePlan,
            instruction="规划代码变更，列出需要新建和修改的文件。只输出和任务相关的文件变更。",
        )
        await node.fill(req=req_context, llm=self.model_client, max_tokens=2000)
        return node.instruct_content

    async def _generate_file(self, path: str, purpose: str, title: str, description: str, existing_code: Dict) -> str:
        """Phase 2a: 生成新文件"""
        # 如果是 HTML 且已有 index.html，提供已有代码参考
        ref = ""
        for fp, code in reversed(existing_code.items()):
            if fp.endswith((".js", ".ts", ".mjs", ".html")) and len(ref) < 5000:
                ref += f"\n## 已有文件 {fp}（保持接口一致）\n" + (
                    code if len(code) <= 2200 else code[:1000] + "\n…\n" + code[-1200:])

        prompt = f"""生成文件 `{path}`。
用途: {purpose}
任务: {title} — {description[:8500]}
{ref}

请用单个 ``` 代码块包裹输出该文件的完整源码，禁止在代码块外附加任何解释、总结或前言后语。"""

        return await self._request_source(path, prompt)

    async def _modify_file(self, path: str, original: str, changes: str, title: str) -> str:
        """Phase 2b: 修改已有文件

        关键：原文件一定要完整传给 LLM，不能截断。历史 [:3000] 截断导致
        LLM 把"截断的 HTML"误认为是"不完整文件"，按自己想象重写整个页面。
        只在真的超长（>20k）时才截断，并加显式 marker。
        """
        if len(original) <= 20000:
            original_block = original
        else:
            original_block = original[:20000] + (
                f"\n\n/* ... [文件截断显示：原文共 {len(original)} 字符，"
                f"当前只给出前 20000；未展示部分保留不变] ... */"
            )

        prompt = f"""修改文件 `{path}`。

## 需要的改动
{changes}

## 任务背景
{title}

## 原文件内容（按工单范围修改）
```
{original_block}
```

请用单个 ``` 代码块包裹输出修改后的完整文件内容，禁止在代码块外输出任何解释、总结或前言后语。
⚠️ **硬要求**：
- 未要求替换的功能和结构应保留；工单明确要求替换的旧入口或界面请按新需求实现。
- 不要添加未要求的示例、模板或占位内容。提供的文件内容就是输入，不需要调用工具。"""

        return await self._request_source(path, prompt)

    async def _request_source(self, path, prompt):
        for attempt in range(2):
            try:
                raw = await self.model_client.chat([{"role": "user", "content": prompt}],
                                                   temperature=0.3, max_tokens=8000)
            except Exception as exc:
                logger.warning("生成文件 %s 失败: %s", path, exc)
                return ""
            if not raw or raw.startswith(("[LLM_UNAVAILABLE]", "[CLI错误]", "[已停止]")):
                return ""
            content, note = strip_code_fences(raw, path)
            if note:
                logger.warning("%s 净化: %s", path, note)
            defects = find_content_defects(content, path)
            if not defects:
                return content
            logger.warning("%s 拒收: %s", path, defects)
            if attempt or "模型返回了工具协议而不是源文件" not in defects:
                return ""
            prompt += "\n上次返回的是工具调用，未得到文件。无需访问文件系统，请直接返回此文件的完整源码。"
        return ""


def _format_reflection_block(reflection: Dict[str, Any], retry_count: int) -> str:
    """把 ReflectionAction 的结构化反思渲染成 prompt 段落。
    仅在重试场景（retry_count > 1 且有 reflection）时注入。"""
    if not reflection or retry_count <= 1:
        return ""

    missed = reflection.get("missed_requirements") or []
    changes = reflection.get("specific_changes") or []

    missed_lines = "\n".join(f"  - {x}" for x in missed) if missed else "  (无)"
    changes_lines = "\n".join(f"  - {x}" for x in changes) if changes else "  (无)"

    return f"""
## ⚠️ 上一次失败的反思（第 {retry_count - 1} 次失败后，这是第 {retry_count} 次尝试）

**根本原因**：{reflection.get('root_cause', '') or '(未提供)'}

**上次漏掉/误解的需求点**：
{missed_lines}

**上次自测环节为何没拦住**：{reflection.get('previous_attempt_issue', '') or '(未提供)'}

**本次策略调整**：{reflection.get('strategy_change', '') or '(未提供)'}

**具体必须执行的修改**：
{changes_lines}

⚠️ 本次**必须**按上述具体修改指令执行，不能再犯同样的错误。规划时要明确标注哪些 change 对应哪个文件变更。
"""
