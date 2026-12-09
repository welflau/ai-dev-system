"""视觉规范完成后的产物和阶段评论。"""
import json

from models import TicketStatus
from repositories.artifacts import StageArtifact
from .content_stage import finish
from .context import ResultContext


async def handle_art(ctx: ResultContext) -> None:
    tokens = ctx.result.get("design_tokens")
    artifact = StageArtifact("art_design", f"视觉规范 - {ctx.ticket['title']}",
                             ctx.result.get("art_content", ctx.result_json),
                             json.dumps({"tokens": tokens}) if tokens else None)
    await finish(ctx, TicketStatus.ART_DESIGN_DONE.value, "视觉规范完成，资产清单已生成",
                 artifact=artifact, comment="✅ 视觉规范完成，资产清单已生成。")
