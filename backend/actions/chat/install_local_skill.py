"""InstallLocalSkillAction — 把用户给的本地目录（含 SKILL.md）安装成 Skill。

scope:
  - system   → 装到 backend/skills/use_skills/（ADS 全局助手可见，随 skill_loader 热重载）
  - codebuddy → 装到 ~/.codebuddy/skills/（CodeBuddy CLI 原生可发现）

实现放在 L2 的 skill_install.py（api/chat 的端点也用它，L1 不反向依赖 L3）。
"""
from typing import Any, Dict

from actions.base import ActionBase, ActionResult
from skill_install import _SCOPES, install_local_skill_impl


class InstallLocalSkillAction(ActionBase):

    @property
    def name(self) -> str:
        return "install_local_skill"

    @property
    def description(self) -> str:
        return "把本地目录（含 SKILL.md）安装成 Skill：ADS 系统 use_skills/ 或 CodeBuddy ~/.codebuddy/skills/"

    @property
    def tool_schema(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": (
                "把用户给出的本地目录安装成一个 Skill（目录下必须有 SKILL.md）。\n"
                "scope=system → 装到 ADS 系统 use_skills/（本系统的全局助手可见）；"
                "scope=codebuddy → 装到 ~/.codebuddy/skills/（CodeBuddy CLI 原生可发现）。\n"
                "name 留空时用源目录名；overwrite=true 时覆盖已存在的同名 Skill。"
                "当用户说「这个目录装成 skill」「这种skill」「安装这个 skill」且给了本地路径时使用。"
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "source_path": {"type": "string", "description": "本地目录绝对路径"},
                    "scope": {
                        "type": "string", "enum": list(_SCOPES),
                        "description": "装到哪：system（ADS 全局助手，默认）或 codebuddy（CodeBuddy CLI）",
                    },
                    "name": {"type": "string", "description": "目标目录名，留空用源目录名"},
                    "overwrite": {"type": "boolean", "description": "已存在同名时是否覆盖，默认否"},
                },
                "required": ["source_path"],
            },
        }

    async def run(self, context: Dict[str, Any]) -> ActionResult:
        result = await install_local_skill_impl(
            source_path=context.get("source_path") or "",
            scope=context.get("scope") or "system",
            name=context.get("name") or "",
            overwrite=bool(context.get("overwrite")),
        )
        if not result.get("ok"):
            return ActionResult(success=False, error=result.get("error") or "安装失败")
        return ActionResult(
            success=True,
            data={"type": "skill_installed", "dir_name": result["dir_name"], "scope": result["scope"],
                  "name": result["name"], "skill_content": result["skill_content"]},
            message=result.get("message") or "已安装",
        )
