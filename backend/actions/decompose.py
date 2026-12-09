"""
Action: 需求拆单（基于项目理解 + 复杂度判断）
- 简单需求（改颜色/改文案）→ 1 个工单，跳过架构
- 中等需求 → 2-3 个工单
- 复杂需求 → 正常拆多个工单
"""
import logging
from typing import Any, Dict
from actions.base import ActionBase, ActionResult
from actions.action_node import ActionNode
from actions.schemas import DecomposeOutput

logger = logging.getLogger("action.decompose")


class DecomposeAction(ActionBase):

    @property
    def name(self) -> str:
        return "decompose"

    @property
    def description(self) -> str:
        return "基于项目理解拆单（自动判断复杂度，简单需求不过度拆分）"

    async def run(self, context: Dict[str, Any]) -> ActionResult:
        title = context.get("title", "")
        description = context.get("description", "")
        priority = context.get("priority", "medium")
        existing_files = context.get("existing_files", [])
        existing_code = context.get("existing_code", {})
        project_summary = context.get("project_summary", {})
        docs_prefix = context.get("docs_prefix", "docs/")

        # 项目理解上下文
        summary_section = ""
        if project_summary:
            features = project_summary.get("features", [])
            file_roles = project_summary.get("file_roles", [])
            tech = project_summary.get("tech_stack", "")
            if features:
                summary_section += f"\n## 项目现有功能\n" + "\n".join(f"  - {f}" for f in features) + "\n"
            if file_roles:
                summary_section += "\n## 关键文件职责\n"
                for fr in file_roles[:10]:
                    if isinstance(fr, dict):
                        summary_section += f"  - {fr.get('path', '')}: {fr.get('role', '')}\n"
                    else:
                        summary_section += f"  - {fr}\n"
            if tech:
                summary_section += f"\n技术栈: {tech}\n"

        # 已有代码上下文
        code_context = ""
        if existing_files:
            code_files = [f for f in existing_files if not f.startswith(("docs/", "tests/", ".git", "build/"))]
            if code_files:
                code_context += f"\n## 项目文件（{len(code_files)} 个）\n" + "\n".join(f"  - {f}" for f in code_files[:15]) + "\n"

        traits = context.get("project_traits") or []
        video = "pipeline:video" in traits or "category:video" in traits
        rules = """## 视频制片拆单规则
一张 feature 工单会执行从简报到交付的完整 Director 流程。按独立作品拆：
一支短片（即使包含多幕、多段、反复试片）只建一单。仅委托多部独立交付的作品时按作品分别建单。
简报、剧本、声音、画风、分镜、首段试片、批量片段是同一工单的阶段，不为这些阶段单独建票。
保留原稿仓库路径、人物、叙事模式及验收规格，module 用 production，dependencies 只引用真正依赖的作品索引。
""" if video else """
## 拆单规则

**首先判断复杂度**:
- **simple**（改颜色/改文案/改配置/修小 bug）→ 只拆 1 个工单，工单标题直接描述改动
- **medium**（新增小功能/修改交互/页面调整）→ 2-3 个工单
- **complex**（新模块/架构变更/大功能）→ 4-6 个工单

**重要**:
- 已有功能不要重复拆单
- 如果只需要修改一个文件就能完成，只拆 1 个工单
- 每个工单的 module 字段指定是 frontend/backend/design 等
- subtasks 用字符串列表（如 ["修改背景色", "调整文字对比度"]）
- **dependencies 必须填**：填当前工单依赖的前置工单索引列表（0-based int）
  - 无前置 → []；工单1 依赖工单0 → [0]；工单2 同时依赖0和1 → [0,1]
  - 复杂需求应形成有序链，避免所有工单平行开发互相冲突，示例：
    [{"title":"建数据模型","dependencies":[]}, {"title":"实现逻辑","dependencies":[0]}, {"title":"写UI","dependencies":[1]}]"""
        req_context = f"## 需求\n标题: {title}\n描述: {description}\n优先级: {priority}\n{summary_section}{code_context}\n{rules}"

        # Self-Consistency 投票（opt-in via SOP config）：
        # 拆单是典型的主观发散任务（同一个需求不同拆法差异很大），开启后生成 N=3 候选
        # → Critic LLM 选 best。默认关闭，SOP config.self_consistency=true 时开启。
        sop_cfg = context.get("sop_config") or {}
        use_consistency = bool(sop_cfg.get("self_consistency", False))

        def _new_node():
            return ActionNode(
                key="decompose",
                expected_type=DecomposeOutput,
                instruction=("作为制片人，按需求中独立交付的作品数建单，不按制作阶段或镜头建单。"
                             if video else "作为产品经理，先判断需求复杂度（simple/medium/complex），再合理拆单。简单需求不要过度拆分。每个工单必须填写 dependencies 字段（前置工单的0-based索引列表），确保工单形成有序的依赖链而非全部平行。"),
            )

        vote_info = None
        if use_consistency:
            from actions.voting import fill_with_consistency
            n = int(sop_cfg.get("consistency_n", 3) or 3)
            temp = float(sop_cfg.get("consistency_temperature", 0.8) or 0.8)
            try:
                best_node, all_nodes, judge_info = await fill_with_consistency(
                    _new_node, req=req_context, llm=self.model_client,
                    n=n, temperature=temp, max_tokens=4000,
                    task_desc=f"为需求「{title}」做合理拆单（不过度拆分简单需求）",
                )
                node = best_node
                vote_info = {
                    "stage": "decompose",
                    "n_candidates": len(all_nodes),
                    "best_index": judge_info.get("best_index"),
                    "reasoning": judge_info.get("reasoning"),
                    "fallback": judge_info.get("fallback", False),
                    "temperature": temp,
                }
            except Exception as e:
                logger.warning("Self-Consistency 失败，降级到单次调用: %s", e)
                node = _new_node()
                await node.fill(req=req_context, llm=self.model_client, max_tokens=4000)
        else:
            node = _new_node()
            await node.fill(req=req_context, llm=self.model_client, max_tokens=4000)

        output = node.instruct_content
        if output and output.tickets:
            complexity = output.complexity or "medium"
            prd_md = f"# PRD — {title}\n\n**复杂度**: {complexity}\n\n{output.prd_summary}\n"
            logger.info("✅ 需求拆单: %s → 复杂度=%s, %d 个工单", title[:20], complexity, len(output.tickets))
            result_data = {
                "prd_summary": output.prd_summary,
                "tickets": output.tickets,
                "complexity": complexity,
            }
            if vote_info:
                result_data["_consistency_vote"] = vote_info
            return ActionResult(
                success=True,
                data=result_data,
                files={f"{docs_prefix}PRD.md": prd_md},
            )

        # 降级
        logger.warning("⚠️ 需求拆单 LLM 失败，使用降级")
        return self._fallback(title, description, docs_prefix, video=video)

    def _fallback(self, title: str, description: str, docs_prefix: str, *, video: bool = False) -> ActionResult:
        tickets = [
            {"title": f"{title}", "description": description if video else description[:200],
             "type": "feature", "module": "production" if video else "frontend", "priority": 2, "estimated_hours": 4,
             "subtasks": [] if video else ["实现功能", "自测验证"], "dependencies": []},
        ]
        return ActionResult(
            success=True,
            data={"prd_summary": f"[降级] {title}", "tickets": tickets, "complexity": "simple"},
            files={f"{docs_prefix}PRD.md": f"# PRD — {title}\n\n{description}\n"},
        )
