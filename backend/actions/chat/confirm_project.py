"""
ConfirmProjectAction — 识别到用户想新建项目时，返回前端展示的确认卡片

对 LLM 暴露为 tool（Anthropic tool_use），ChatAssistantAgent 在 P2 接入后
全局聊天里 LLM 识别"建项目"意图即调用本工具产出草稿卡片。

与 CreateProjectAction 的区别：
- ConfirmProjectAction 只生成草稿卡片，不碰 Git、不碰数据库
- CreateProjectAction 真正落库（用户在前端点击确认后，由 /confirm-create-project 端点触发）

v1.1 新增：支持「打开本地目录」手动挡模式
- local_path 有值时，自动调用 scan-directory 识别 VCS/traits
- 新增 mode（auto/manual）、extra_paths 字段
"""
from typing import Any, Dict
from actions.base import ActionBase, ActionResult


from project_draft import missing_create_traits as missing_create_traits, prepare


class ConfirmProjectAction(ActionBase):

    @property
    def name(self) -> str:
        return "confirm_project"

    @property
    def description(self) -> str:
        return "识别到用户想新建项目或打开本地目录时，生成项目草稿让用户确认。不直接创建，不碰 Git 不写库。"

    @property
    def tool_schema(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": (
                "当用户明确想新建项目，或发送了一个**没附带任何动作**的本地目录路径"
                "（默认视作打开/纳管成项目）时使用。"
                "此工具只产出草稿给用户确认，不会真的创建项目。\n\n"
                "【两种使用场景】\n"
                "1. 用户光秃秃发一个本地路径（如 F:\\MyGame，后面没跟动作/问题）→ 填 local_path，"
                "系统自动识别，mode 设为 manual（手动挡），其他字段可留空\n"
                "2. 用户明确想新建项目 → 填 name/traits 等，mode 设为 auto（自动挡）\n\n"
                "⛔ 路径后面跟了任何动作或问题就**不要调用**："
                "「怎么运行/怎么启动」（问怎么用）、「这是什么项目」（提问）、「看看/分析」（看内容）、"
                "「这种skill」（想装 skill）——这些是「用这个项目」，不是「纳管/新建」，按那个动作处理即可。\n\n"
                "⚠️ 新建软件/游戏项目时 traits 必填，至少含 platform:* 和 category:*。"
                "AI 视频/漫剧用 category:video + pipeline:video 即可，不要加 platform:web。"
                "打开本地路径时 traits 可留空（系统自动检测）。"
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "项目名称。打开本地路径时可留空，系统自动从目录名/特征文件读取。",
                    },
                    "local_path": {
                        "type": "string",
                        "description": (
                            "本地目录路径。用户发送类似路径的消息时填此字段，"
                            "系统会自动扫描识别 git/P4/traits 等信息。"
                            "例：F:\\ADS_Projects\\MyGame 或 /home/user/project"
                        ),
                    },
                    "mode": {
                        "type": "string",
                        "enum": ["auto", "manual"],
                        "description": (
                            "运行模式。manual=手动挡（直接对话修改文件，不自动 commit/提交），"
                            "auto=自动挡（工单流转+自动 commit）。"
                            "打开本地已有项目时建议 manual，全新项目建议 auto。"
                        ),
                    },
                    "git_remote_url": {
                        "type": "string",
                        "description": "Git 远程仓库 URL，新建项目时填写",
                    },
                    "traits": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "项目特征标签，从 trait_taxonomy 选。"
                            "软件/游戏项目至少 platform:* + category:*；"
                            "AI 视频/漫剧用 category:video + pipeline:video，不要加 platform:web；"
                            "打开本地路径时可留空。"
                        ),
                    },
                    "preset_id": {
                        "type": "string",
                        "description": "可选 preset 名（webapp/web-game/ue5-game 等）",
                    },
                    "description": {
                        "type": "string",
                        "description": "项目简要描述，可选",
                    },
                    "tech_stack": {
                        "type": "string",
                        "description": "技术栈，可选，打开本地路径时系统自动识别",
                    },
                    "local_repo_path": {
                        "type": "string",
                        "description": "本地仓库路径，留空则自动生成到 backend/projects/ 下",
                    },
                },
                "required": [],  # local_path 模式下无必填字段
            },
        }

    async def run(self, context: Dict[str, Any]) -> ActionResult:
        return await prepare(context)
