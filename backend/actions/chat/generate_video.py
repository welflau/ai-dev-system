"""GenerateVideoAction — 用户想直接生成一段短视频时，弹出参数确认卡；点了「生成」才入队。

与视频项目的区别：这里是一句话出一段片子，不建项目、不拆需求。
生成本身不在这次工具调用里做（排队 + 生成常常好几分钟，超出一次对话的时间预算）。
"""
from typing import Any, Dict

from actions.base import ActionBase, ActionResult
from chat_video import ASPECTS, PROVIDERS, RESOLUTIONS, card_payload, normalize_options

_PROMPT = (
    "视频画面描述：场景、主体、镜头运动、光线和风格。"
    "用户上传了图并希望画面从这张图开始时，把图里的内容也描述进去。"
)
_USE_IMAGE = (
    "用户本轮附了图片、并且想让画面以这张图为起点（图生视频）时为 true，"
    "系统会取会话里最近上传的图作首帧。没有图片或不希望用图时为 false。"
)


class GenerateVideoAction(ActionBase):

    @property
    def name(self) -> str:
        return "generate_video"

    @property
    def description(self) -> str:
        return "用户想直接生成一段短视频时，弹出参数确认卡让用户确认，点了「生成」才在后台生成。"

    @property
    def tool_schema(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": (
                "当用户想马上得到一段视频（如「生成这个场景的视频」「做一段无人机视角」）时使用。"
                "只出一张参数确认卡，用户点「生成」后才在后台排队生成，完成后视频会回到聊天里。"
                "适用于一句话出一段片子的即时需求；要做多集、成片或系列剧时应建议建 AI 视频项目，而不是用本工具。"
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "prompt": {"type": "string", "description": _PROMPT},
                    "duration": {
                        "type": "integer",
                        "description": "时长（秒），4~15，默认 5。越长越贵，没有明确要求时用 5。",
                    },
                    "aspect_ratio": {
                        "type": "string",
                        "enum": list(ASPECTS),
                        "description": "画面比例，默认 16:9；竖屏用 9:16。",
                    },
                    "resolution": {
                        "type": "string",
                        "enum": list(RESOLUTIONS),
                        "description": "分辨率，默认 720p。1080p 更贵。",
                    },
                    "provider": {
                        "type": "string",
                        "enum": list(PROVIDERS),
                        "description": "后端：lightai（公司内部，默认）或 minimax_h3（鼠鼠工具卡密中转，排队较久）。用户没有指定时留空。",
                    },
                    "use_image": {"type": "boolean", "description": _USE_IMAGE},
                },
                "required": ["prompt"],
            },
        }

    async def run(self, context: Dict[str, Any]) -> ActionResult:
        opts = normalize_options(context)
        if not opts["prompt"]:
            return ActionResult(success=False, error="视频画面描述不能为空")
        return ActionResult(success=True, data=card_payload(opts))
