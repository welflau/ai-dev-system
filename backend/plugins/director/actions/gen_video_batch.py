"""批量生成：内部处理后续片段，LLM 只调一次。"""
from __future__ import annotations

from typing import Any, Dict, List

from actions.base import ActionBase, ActionResult
from plugins.director.actions.gen_video import GenVideoAction


class GenVideoBatchAction(ActionBase):
    available_for_traits = {"any_of": ["category:video", "pipeline:video"]}

    @property
    def name(self) -> str:
        return "gen_video_batch"

    @property
    def description(self) -> str:
        return (
            "按 shot_prompts 批量生成片段 2 及之后的视频。"
            "跳过已确认的片段 1。缺 Key 时整批停止，不改讲稿。"
        )

    def tool_schema(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": {
                "type": "object",
                "properties": {
                    "clips": {
                        "type": "array",
                        "description": "逐段填写 filename、prompt，可选 duration、engine、sound、first_frame、last_frame、ref_images、ref_audio。",
                        "items": {"type": "object"},
                    },
                    "work_slug": {"type": "string"},
                    "backend": {"type": "string"},
                    "sound": {"type": "boolean", "description": "LightAI 音频开关；MiniMax H3 不传"},
                    "allow_cost_unlock": {"type": "boolean", "description": "仅在用户确认偏离 Drama 成本锁后使用"},
                    "aspect_ratio": {"type": "string"},
                    "resolution": {"type": "string"},
                },
                "required": ["clips"],
            },
        }

    async def run(self, context: Dict[str, Any]) -> ActionResult:
        clips = context.get("clips")
        if not isinstance(clips, list):
            return ActionResult(success=False, error="clips 必须是片段列表")
        if context.get("ticket_id") or context.get("skill_id") == "director-batch-gen":
            from video_clip_plan import load_ticket_plan
            try:
                plan = load_ticket_plan(context.get("repo_path"), context.get("work_slug") or context.get("slug"),
                                        context.get("ticket_id"), context.get("project_id"))
                seen = set()
                for item in clips:
                    number = plan.number(str(item.get("filename") or "") if isinstance(item, dict) else "")
                    if number in seen:
                        raise ValueError(f"片段{number:02d} 在同一批提交中重复。")
                    seen.add(number)
                if plan.total == 1 and plan.has_trial():
                    return ActionResult(success=True, data={"command": "gen_video_batch", "results": []},
                                        message="简报只有已生成的片段01，无后续片段。")
                if not (seen - {1}):
                    raise ValueError("没有待生成的后续片段，请检查简报和试片。")
                context = {**context, "skill_id": "director-batch-gen", "work_slug": plan.folder.name}
            except (ValueError, OSError, RuntimeError) as exc:
                return ActionResult(success=False, error=str(exc), data={"invalid_clip_plan": True})
        elif not clips:
            return ActionResult(success=False, error="clips 不能为空")
        gen = GenVideoAction()
        results: List[Dict[str, Any]] = []
        for item in clips:
            if not isinstance(item, dict):
                continue
            filename = str(item.get("filename") or "")
            if filename in {"片段01.mp4", "clip01.mp4"}:
                continue
            sub = {
                **context,
                **{k: item[k] for k in ("first_frame", "last_frame", "ref_images", "ref_audio",
                                        "engine", "sound") if k in item},
                "prompt": item.get("prompt") or "",
                "filename": filename,
                "duration": item.get("duration", context.get("duration", 15)),
            }
            one = await gen.run(sub)
            results.append({
                "filename": filename,
                "success": one.success,
                "error": one.error,
                "data": one.data,
            })
            if not one.success and (one.data or {}).get("env_missing"):
                return ActionResult(
                    success=False,
                    error=one.error,
                    data={
                        "env_missing": True,
                        "command": str((one.data or {}).get("command") or "gen_video_batch"),
                        "task_id": (one.data or {}).get("task_id") or "",
                        "results": results,
                    },
                )
            if not one.success:
                break
        failed = [r for r in results if not r["success"]]
        return ActionResult(
            success=not failed,
            error=(f"{failed[0]['filename']} 失败，已停止后续生成：{failed[0]['error'] or '未返回视频'}" if failed else ""),
            data={
                "command": "gen_video_batch",
                "results": results,
            },
            message=f"批量 {len(results)} 段，失败 {len(failed)}",
        )
