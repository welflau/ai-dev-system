"""导演工单的片段预算取自工单自己的作品简报。"""
import json
import re
from dataclasses import dataclass
from pathlib import Path

from work_package import checked_package_dir, ticket_slug


@dataclass(frozen=True)
class ClipPlan:
    folder: Path
    total: int

    def number(self, filename):
        match = re.fullmatch(r"片段([0-9]{2})\.mp4", filename)
        if not match or not 1 <= int(match[1]) <= self.total:
            raise ValueError(f"{filename!r} 不在本工单的 {self.total} 段计划内；请使用片段NN.mp4。")
        return int(match[1])

    def has_trial(self):
        path = self.folder / "video" / "片段01.mp4"
        return path.resolve().is_relative_to(self.folder) and path.is_file() and path.stat().st_size > 0


def load_ticket_plan(repo, slug, ticket_id, project_id):
    if not repo or not ticket_id:
        raise ValueError("缺少项目目录或工单编号，无法核对制片简报。")
    work = checked_package_dir(repo, slug or ticket_slug(repo, ticket_id) or "")
    if work is None:
        raise ValueError("找不到指定的作品包，无法核对制片简报。")
    path = work / "video_brief.json"
    if path.resolve().parent != work:
        raise ValueError("简报不在当前作品包。")
    return ClipPlan(work, read_clip_count(path, ticket_id, project_id))


def read_clip_count(path, ticket_id, project_id):
    try:
        brief = json.loads(path.read_text(encoding="utf-8-sig"))
    except (ValueError, OSError, RecursionError) as exc:
        raise ValueError("video_brief.json 缺失或不可读，无法核对片段计划。") from exc
    if (not isinstance(brief, dict) or brief.get("ticket_id") != ticket_id
            or brief.get("project_id") not in (None, project_id)):
        raise ValueError("简报不属于当前工单，请核对 ticket_id 和作品包。")
    total = brief.get("total_clips")
    if type(total) is not int or not 1 <= total <= 99:
        raise ValueError("简报 total_clips 必须是 1–99 的整数。")
    return total
