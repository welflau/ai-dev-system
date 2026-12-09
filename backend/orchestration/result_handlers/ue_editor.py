"""UE 编辑器的成功产物和业务失败日志。"""
from repositories.artifacts import StageArtifact
from .content_stage import finish
from .context import ResultContext


async def handle_ue_editor(ctx: ResultContext) -> None:
    result = ctx.result
    if result.get("status") != "success":
        failure = str(result.get("message") or "UE 内容生成未成功")
        await finish(ctx, "ue_content_failed", f"UE 内容生成失败 · {failure[:200]}", action="reject", level="warning",
                     detail={"error": failure, "failed": result.get("failed")})
        return
    message = str(result.get("message", ""))
    await finish(ctx, "ue_content_done", f"UE 内容已生成：{message[:120]}", action="complete",
                 artifact=StageArtifact("ue_content", f"UE 内容 - {ctx.ticket['title']}", ctx.result_json),
                 detail={"imported": result.get("imported"), "assets": result.get("assets")},
                 comment=f"✅ UE 内容已写入 Editor。{message[:150]}")
