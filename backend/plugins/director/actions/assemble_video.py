"""本地顺次拼接已生成的有声片段；不派发生成请求。"""
from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
from pathlib import Path

from actions.base import ActionBase, ActionResult
from work_package import ticket_slug


async def _run_ffmpeg(cmd, cwd):
    proc = await asyncio.create_subprocess_exec(*cmd, cwd=cwd, stdout=asyncio.subprocess.DEVNULL,
                                                stderr=asyncio.subprocess.PIPE)
    try:
        _, err = await proc.communicate()
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode:
        raise ValueError("合片失败：" + err.decode(errors="replace")[-350:])


class AssembleVideoAction(ActionBase):
    available_for_traits = {"any_of": ["category:video", "pipeline:video"]}
    name = "assemble_video"
    description = "将当前工单简报指定的全部有声分段按编号拼成 720p MP4。"

    def tool_schema(self):
        return {"name": self.name, "description": self.description,
                "input_schema": {"type": "object", "properties": {}}}

    async def run(self, context):
        repo = Path(context.get("repo_path") or ".").resolve()
        slug = ticket_slug(str(repo), context.get("ticket_id") or "")
        if not slug or Path(slug).name != slug:
            return ActionResult(success=False, error="没有有效的当前作品包")
        pkg = (repo / "works" / slug).resolve()
        if pkg.parent != repo / "works":
            return ActionResult(success=False, error="作品包不在当前项目")
        try:
            brief = json.loads((pkg / "video_brief.json").read_text(encoding="utf-8"))
            if not context.get("ticket_id") or brief.get("ticket_id") != context["ticket_id"]:
                raise ValueError("作品包不属于此工单")
            count = int(brief["total_clips"])
            if not 1 <= count <= 16:
                raise ValueError("合片限 1–16 段")
            dims = {"16:9": "1280:720", "9:16": "720:1280", "1:1": "720:720"}
            if brief.get("resolution") != "720p" or brief.get("ratio") not in dims:
                raise ValueError("当前合片仅支持 720p 横屏、竖屏或方形")
            size = dims[brief["ratio"]]
            files = [pkg / "video" / f"片段{i:02d}.mp4" for i in range(1, count + 1)]
            for f in files:
                if f.resolve().parent != pkg / "video" or not f.is_file() or not f.stat().st_size:
                    raise ValueError(f"缺少有效的 {f.name}")
            exe = shutil.which("ffmpeg")
            if not exe:
                raise ValueError("找不到 ffmpeg；保留全部分段")
            final = pkg / "成片.mp4"
            with tempfile.TemporaryDirectory(dir=pkg) as stage:
                tmp = Path(stage) / "master.mp4"
                base = [exe, "-v", "error", "-y"]
                async def join():
                    items = []
                    for i, f in enumerate(files):
                        name = f"part{i:02d}.mp4"
                        await _run_ffmpeg(base + ["-i", str(f), "-map", "0:v:0", "-map", "0:a:0",
                            "-vf", f"scale={size},setsar=1", "-r", "24", "-pix_fmt", "yuv420p",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-ar", "48000",
                            "-ac", "2", "-c:a", "aac", "-strict", "-2", "-b:a", "128k", name], stage)
                        items.append("file " + name)
                    (Path(stage) / "list.txt").write_text("\n".join(items) + "\n", encoding="ascii")
                    await _run_ffmpeg(base + ["-f", "concat", "-i", "list.txt", "-c", "copy",
                                              "-movflags", "+faststart", tmp.name], stage)
                await asyncio.wait_for(join(), timeout=600)
                if not tmp.is_file() or not tmp.stat().st_size:
                    raise ValueError("合片未输出非空文件")
                tmp.replace(final)
            return ActionResult(success=True, data={"path": final.relative_to(repo).as_posix(),
                                "bytes": final.stat().st_size, "clips": [f.name for f in files]})
        except (ValueError, OSError, KeyError, TypeError, asyncio.TimeoutError) as exc:
            return ActionResult(success=False, error=str(exc) or "合片超时；已保留分段")
