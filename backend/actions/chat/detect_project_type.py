"""把项目特征检测结果转换成聊天动作的响应。"""
import asyncio
from pathlib import Path
from typing import Any, Dict

from actions.base import ActionBase, ActionResult
from project_detection import RULES, _match_rule, _extract_deps, _match_preset_by_traits, _compute_warnings, detect_traits


class ProjectTypeDetectorAction(ActionBase):
    """扫描仓库根目录文件特征，推断 traits candidates"""

    @property
    def name(self) -> str:
        return "detect_project_type"

    @property
    def description(self) -> str:
        return "扫描仓库根目录，按文件特征规则推断项目 traits + 建议的 preset"

    @property
    def tool_schema(self) -> Dict[str, Any]:
        # 不对 LLM 暴露，程序化调用
        return {
            "name": self.name,
            "description": "（内部用）扫描仓库推断 traits，导入现有项目时使用",
            "input_schema": {
                "type": "object",
                "properties": {
                    "repo_path": {"type": "string"},
                },
                "required": ["repo_path"],
            },
        }

    async def run(self, context: Dict[str, Any]) -> ActionResult:
        repo_path = (context.get("repo_path") or "").strip()
        if not repo_path:
            return ActionResult(success=False, error="缺 repo_path")

        root = Path(repo_path)
        if not root.is_dir():
            return ActionResult(success=False, error=f"路径不是目录或不存在: {repo_path}")

        return ActionResult(success=True, data=await asyncio.to_thread(detect_traits, root))
