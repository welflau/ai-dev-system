"""
CreateRequirementAction — 真正创建需求并自动触发拆单

与 ConfirmRequirementAction 的区别：
- ConfirmRequirementAction 只生成草稿卡片，不碰数据库
- CreateRequirementAction 直接写库 + 状态 submitted → analyzing + 调度 ProductAgent 拆单

调用来源：
1. 用户在前端点击确认创建按钮（走 /confirm-create 端点）
2. 旧 [ACTION:CREATE_REQUIREMENT] 路径（当前 prompt 已禁止，但解析器仍支持作为兜底）
"""
from typing import Any, Dict

from actions.base import ActionBase, ActionResult
from database import db
from requirement_submission import VALID_PRIORITIES as _VALID_PRIORITIES, from_chat


class CreateRequirementAction(ActionBase):

    @property
    def name(self) -> str:
        return "create_requirement"

    @property
    def description(self) -> str:
        return "直接创建需求并自动触发 ProductAgent 分析拆单（用于用户确认后的实际落库）"

    @property
    def tool_schema(self) -> Dict[str, Any]:
        # 注意：本 Action 不对 LLM 暴露为 tool——LLM 只应调用 confirm_requirement 产出草稿。
        # 此 schema 保留只是为了接口一致，P2 接入 tool_use 时会从 action_classes 里排除本项。
        return {
            "name": self.name,
            "description": "（内部用）直接创建需求——LLM 不应直接调用此工具，应通过 confirm_requirement 让用户确认。",
            "input_schema": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "priority": {"type": "string", "enum": list(_VALID_PRIORITIES)},
                },
                "required": ["title", "description"],
            },
        }

    async def run(self, context: Dict[str, Any]) -> ActionResult:
        project_id = context.get("project_id")
        if not project_id:
            return ActionResult(success=False, error="缺少 project_id")

        try:
            card = await from_chat(db, project_id, context.get("title"), context.get("description"), context.get("priority"),
                                   paused=bool(context.get("paused")), message_id=context.get("source_message_id"),
                                   session_id=context.get("source_session_id"))
        except ValueError as exc:
            return ActionResult(success=False, data={"type": "error", "message": str(exc)})
        return ActionResult(success=True, data=card)
