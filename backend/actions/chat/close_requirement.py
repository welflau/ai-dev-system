"""
CloseRequirementAction — 关闭/取消需求
关闭时会级联取消该需求下所有未完成的工单
"""
from typing import Any, Dict

from actions.base import ActionBase, ActionResult
from database import db
from repositories import requirement_lifecycle as lifecycle


class CloseRequirementAction(ActionBase):

    @property
    def name(self) -> str:
        return "close_requirement"

    @property
    def description(self) -> str:
        return "关闭/取消某个需求（终态需求不可关闭），同时取消未完成的工单"

    @property
    def tool_schema(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": (
                "当用户想关闭/取消某个需求时使用。已完成或已取消的需求不可再关闭。"
                "关闭后会同时级联取消该需求下所有未完成的工单。"
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "requirement_id": {
                        "type": "string",
                        "description": "需求 ID 或标题关键词",
                    },
                    "reason": {
                        "type": "string",
                        "description": "关闭原因",
                    },
                },
                "required": ["requirement_id"],
            },
        }

    async def run(self, context: Dict[str, Any]) -> ActionResult:
        project_id = context.get("project_id")
        if not project_id:
            return ActionResult(success=False, error="缺少 project_id")

        card = await lifecycle.close_card(db, project_id, context.get("requirement_id"), context.get("reason"))
        return ActionResult(success=card["type"] != "error", data=card)

    @staticmethod
    async def execute_close(project_id: str, requirement_id: str, reason: str) -> ActionResult:
        """真正执行关闭需求（由前端用户确认后调用）"""
        try:
            data = await lifecycle.close_confirmed(db, project_id, requirement_id, reason)
        except (lifecycle.RequirementNotFound, lifecycle.TerminalRequirement) as exc:
            return ActionResult(success=False, data={"type": "error", "message": str(exc)})
        return ActionResult(success=True, data=data)
