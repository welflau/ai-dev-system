"""Action: 代码开发（使用 ActionNode 结构化输出）"""
import json
import logging
from typing import Any, Dict
from actions.base import ActionBase, ActionResult
from actions.action_node import ActionNode
from actions.schemas import DevOutput

logger = logging.getLogger("action.write_code")


class WriteCodeAction(ActionBase):

    @property
    def name(self) -> str:
        return "write_code"

    @property
    def description(self) -> str:
        return "根据架构设计编写代码（增量开发）"

    async def run(self, context: Dict[str, Any]) -> ActionResult:
        ticket_title = context.get("ticket_title", "")
        ticket_description = context.get("ticket_description", "")
        architecture = context.get("architecture", {})
        module = context.get("module", "other")
        existing_code = context.get("existing_code", {})

        # 精简架构
        arch_summary = ""
        if architecture:
            arch = architecture.get("architecture", architecture)
            compact = {k: arch[k] for k in ("architecture_type", "tech_stack", "module_design") if k in arch}
            arch_summary = json.dumps(compact, ensure_ascii=False, indent=1)[:1500] if compact else ""

        # 已有入口文件
        code_section = ""
        if existing_code:
            for fp in ["index.html", "main.py", "app.py"]:
                if fp in existing_code:
                    code_section = f"\n## 现有入口文件 {fp}\n```\n{existing_code[fp][:2000]}\n```"
                    break

        # Reflexion：重试场景的反思注入
        reflection = context.get("reflection")
        retry_count = int(context.get("retry_count") or 1)
        reflection_block = _format_reflection_block(reflection, retry_count) if reflection else ""

        # Insight 主动注入：历史经验
        prior_insights = context.get("prior_insights", "")
        insights_block = f"\n{prior_insights}\n" if prior_insights else ""

        req_context = f"""## 任务: {ticket_title}
{ticket_description}

## 架构
{arch_summary}
{code_section}
{insights_block}{reflection_block}
要求: 英文文件名 | 只输出本工单需要的完整文件 | 保持所有入口、导出与相对依赖一致。
若需要多个运行平台，提取可共享模块，分别实现平台入口；不要让示例、说明或占位页代替运行代码。
以提供的上下文为准，不读取命令行当前目录；在输出预算内优先完成可运行的最小版本。"""

        # 行为模式标签（来自 SOP stage.mode 字段）
        sop_config = context.get("sop_config") or {}
        mode = sop_config.get("mode", "")
        mode_prefix = {
            "IMPLEMENT": "[MODE: IMPLEMENT] 专注实现，严格遵循架构设计，不擅自扩展范围。",
            "REVIEW":    "[MODE: REVIEW] 以审查者视角审视代码，主动发现至少 3 个具体问题。",
            "DEBUG":     "[MODE: DEBUG] 系统性排查，追踪根因，逐步验证假设。",
        }.get(mode, "")

        # 使用 ActionNode 结构化输出
        node = ActionNode(
            key="write_code",
            expected_type=DevOutput,
            instruction=f"{mode_prefix}\n根据架构实现功能，返回 files 字段包含完整文件内容。".strip(),
        )
        await node.fill(req=req_context, llm=self.model_client, max_tokens=16000)

        output = node.instruct_content
        if output and output.files:
            logger.info("✅ WriteCodeAction 产出 %d 个文件", len(output.files))
            return ActionResult(
                success=True,
                data={"dev_result": output.model_dump(), "estimated_hours": output.estimated_hours},
                files=output.files,
            )

        reason = node.degrade_reason or "模型没有返回可交付的文件"
        logger.warning("代码生成未完成：%s", reason)
        return ActionResult(success=False, message=reason, error=reason)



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

⚠️ 本次**必须**按上述具体修改指令执行，不能再犯同样的错误。
"""
