"""资产生成完成后的清单、占位图提示和阶段评论。"""
import json

from repositories.artifacts import StageArtifact
from .content_stage import finish
from .context import ResultContext


async def handle_artist(ctx: ResultContext) -> None:
    result = ctx.result
    total, sourced, ph, skipped = (result.get(key, 0) for key in ("assets_total", "sourced", "placeholder", "skipped"))
    counts = {"total": total, "sourced": sourced, "placeholder": ph, "skipped": skipped}
    media = result.get("media_paths") or []
    artifact = (StageArtifact("asset_manifest", f"资产落地 - {ctx.ticket['title']}", ctx.result_json,
                              json.dumps(counts, ensure_ascii=False)) if total else None)
    comment = f"✅ 资产落地完成：共 {total} 项，{sourced} 个命中资产库。"
    if ph or skipped:
        comment += f"\n⚠️ {ph} 个占位图需替换" + (f"，{skipped} 项需人工提供" if skipped else "")
    if media:
        comment += "\n🖼️ 产出图片：" + ", ".join(f"`{p}`" for p in media[:12])
    await finish(ctx, "assets_ready", f"资产落地完成：{sourced} 命中资产库 / {ph} 占位图 / {skipped} 待人工",
                 artifact=artifact, detail={**counts, "media_paths": media, "git_files": (ctx.git_result or {}).get("files") or []},
                 comment=comment)
