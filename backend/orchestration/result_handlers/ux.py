"""交互设计完成后的产物和阶段评论。"""
from models import TicketStatus
from repositories.artifacts import StageArtifact
from .content_stage import finish
from .context import ResultContext


async def handle_ux(ctx: ResultContext) -> None:
    artifact = StageArtifact("ux_design", f"UX设计 - {ctx.ticket['title']}", ctx.result.get("ux_content", ctx.result_json))
    await finish(ctx, TicketStatus.UX_DESIGN_DONE.value,
                 f"UX 设计完成：{len(ctx.result.get('component_wireframe',''))} 字符",
                 artifact=artifact, comment="✅ UX 设计完成，交互稿已输出。")
