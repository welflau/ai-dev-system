"""
CreateGithubRepoAction — 在 GitHub 上创建仓库（通过 gh CLI）

默认创建到 AiDS-Projects 组织下，也可指定其他 org 或创建为个人仓库。
返回仓库 HTTPS URL，供 confirm_project 的 git_remote_url 字段使用。

前提：gh CLI 已安装且已 gh auth login。
"""
from github_repos import create_repository, DEFAULT_ORG
from typing import Any, Dict

from actions.base import ActionBase, ActionResult


class CreateGithubRepoAction(ActionBase):

    @property
    def name(self) -> str:
        return "create_github_repo"

    @property
    def description(self) -> str:
        return f"在 GitHub 上创建新仓库（默认在 {DEFAULT_ORG} 组织下），返回仓库 URL"

    @property
    def tool_schema(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": (
                f"在 GitHub {DEFAULT_ORG} 组织下创建一个新仓库，返回仓库 URL。\n"
                "当用户想新建项目但还没有 GitHub 仓库时调用，获得 URL 后再调用 confirm_project。\n"
                "需要本机已安装 gh CLI 并登录（gh auth login）。"
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "repo_name": {
                        "type": "string",
                        "description": "仓库名称，建议用 kebab-case，如 jump-game / my-web-app",
                    },
                    "description": {
                        "type": "string",
                        "description": "仓库描述（可选）",
                    },
                    "private": {
                        "type": "boolean",
                        "description": "是否私有仓库，默认 true",
                    },
                    "org": {
                        "type": "string",
                        "description": f"GitHub 组织名，默认 {DEFAULT_ORG}",
                    },
                },
                "required": ["repo_name"],
            },
        }

    async def run(self, context: Dict[str, Any]) -> ActionResult:
        outcome = await create_repository(context)
        return ActionResult(**outcome)
