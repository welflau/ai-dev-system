"""策划完成时保存 PRD、验收标准和阶段评论。"""
from models import TicketStatus
from repositories.artifacts import StageArtifact
from .content_stage import finish
from .context import ResultContext


async def handle_planner(ctx: ResultContext) -> None:
    artifact = StageArtifact("prd", f"PRD - {ctx.ticket['title']}", ctx.result.get("prd_content", ctx.result_json))
    await finish(ctx, TicketStatus.PLANNING_DONE.value,
                 f"PRD 已生成，验收标准：{len(ctx.result.get('acceptance_criteria', ''))} 字符", artifact=artifact,
                 comment=f"✅ PRD 已生成。验收标准：{str(ctx.result.get('acceptance_criteria', '无'))[:200]}")
