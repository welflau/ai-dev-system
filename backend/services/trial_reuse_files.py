"""组装可追溯的补完工作包。只读已登记原件，不复制旧任务标记、归档或任意目录。"""
import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

from video_clip_plan import load_ticket_plan
from work_package import checked_package_dir


def safe_file(root, rel):
    root = Path(root).resolve()
    parts = str(rel or "").replace("\\", "/").split("/")
    if any(p in ("", ".", "..") or ":" in p or p.startswith(".") or p.lower() == "auth.json" for p in parts):
        raise ValueError("不安全的工作包路径")
    path = root.joinpath(*parts)
    if path.resolve() != path or not path.is_file() or not path.stat().st_size:
        raise ValueError(f"原文件缺失或不是普通文件：{path.name}")
    return path


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check_video_frame(path):
    exe = shutil.which("ffmpeg")
    if not exe:
        raise ValueError("未找到 FFmpeg，无法验证已有试片")
    try:
        decoded = subprocess.run([exe,"-v","error","-i",str(path),"-map","0:v:0","-an","-frames:v","1",
                                  "-vf","scale=64:64","-pix_fmt","rgb24","-f","rawvideo","-"],
                                 stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"{path.name} 首帧解码超时") from exc
    if decoded.returncode or len(decoded.stdout) != 64*64*3:
        raise ValueError(f"{path.name} 不能解码出视频首帧，不能送审")


def registered(repo, row):
    if not str(row.get("path") or "").startswith(("artifacts/", "works/")):
        raise ValueError("未登记本地制片文件")
    path = safe_file(repo, row["path"])
    if path.stat().st_size != row.get("size_bytes"):
        raise ValueError(f"{path.name} 与产物登记大小不一致")
    return path


def candidate(repo, rows):
    brief = next((r for r in rows if r.get("kind") == "video_brief"), None)
    trial = next((r for r in rows if r.get("kind") == "clip_trial"), None)
    if not brief or not trial:
        raise ValueError("没有可复核的简报和试片登记")
    data = json.loads(registered(repo, brief).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or not isinstance(data.get("ticket_id"), str) or not data.get("slug"):
        raise ValueError("原简报未登记工单或作品包")
    return data, trial


_DOCS = {"narration_script": "旁白.md", "drama_breakdown": "片段表.md", "shot_prompts": "shot_prompts.md",
         "voice_plan": "voice-plan.md", "character_bible": "character-bible.md", "scene_bible": "scene-bible.md",
         "continuity_matrix": "continuity-matrix.md", "generation_lock": "generation-lock.md"}


def inventory(repo, brief, trial, rows, pid):
    slug, source = brief["slug"], brief["ticket_id"]
    if (Path(repo).resolve() / "works").resolve().parent != Path(repo).resolve():
        raise ValueError("工作包根目录越界")
    if not isinstance(slug, str) or not checked_package_dir(repo, slug):
        raise ValueError("原工作包不可读")
    plan = load_ticket_plan(repo, slug, source, pid)
    if json.loads(safe_file(plan.folder, "video_brief.json").read_text(encoding="utf-8-sig")) != brief:
        raise ValueError("工作简报已变化，请重新核对来源")
    files = {}
    for row in rows:
        meta = json.loads(row.get("metadata") or "{}")
        origin = str(meta.get("rel_path_in_skill_output") or "")
        if not origin.startswith(slug + "/"):
            continue
        rel, kind = origin[len(slug)+1:], row.get("kind")
        if kind in ("clip_trial", "video_clip") and re.fullmatch(r"video/片段[0-9]{2}\.mp4", rel):
            plan.number(rel.split("/")[-1])
        elif kind in ("character_ref", "scene_ref", "voice_anchor") and re.fullmatch(
                r"(?:refs/(?:characters|scenes|continuity)|voices)/[^/\\]+\.(?:png|jpe?g|webp|wav)", rel, re.I):
            pass
        elif kind != "video_brief" or rel != "video_brief.json":
            if _DOCS.get(kind) != rel:
                continue
        if rel not in files:
            files[rel] = (registered(repo, row), row)
    first = files.get("video/片段01.mp4")
    if not first or "video_brief.json" not in files or digest(first[0]) != digest(registered(repo, trial)):
        raise ValueError("本单试片不能和原单已登记文件对应")
    # 逐段提示词不是独立登记；只准从本简报包按计划段号读取。
    for i in range(1, plan.total + 1):
        rel = f"prompts/片段{i:02d}.md"
        if (plan.folder / rel).is_file():
            files[rel] = (safe_file(plan.folder, rel), None)
    return files


def prepare(stage, files, brief, ticket, slug):
    source, old_slug = brief["ticket_id"], brief["slug"]
    manifest = []
    for rel, (src, row) in files.items():
        dest = stage / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if rel == "video_brief.json":
            if json.loads(src.read_text(encoding="utf-8-sig")) != brief:
                raise ValueError("原单登记的简报与来源不符")
            data = {**brief, "ticket_id": ticket["id"], "project_id": ticket["project_id"], "slug": slug,
                    "title": ticket["title"], "recovered_from": {"ticket_id": source, "work_slug": old_slug}}
            dest.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        elif src.suffix.lower() == ".md":
            dest.write_text(src.read_text(encoding="utf-8-sig").replace("works/"+old_slug+"/", "works/"+slug+"/"), encoding="utf-8")
        else:
            shutil.copyfile(src, dest)
            if rel.startswith("video/"):
                check_video_frame(dest)
        manifest.append({"file": rel, "kind": (row or {}).get("kind"), "source_artifact_id": (row or {}).get("id"),
                         "source_path": (row or {}).get("path") or f"works/{old_slug}/{rel}",
                         "sha256": digest(dest), "size": dest.stat().st_size})
    for sub in ("voices", "video", "archive", "refs", "prompts"):
        (stage / sub).mkdir(exist_ok=True)
    (stage / "reuse-manifest.json").write_text(json.dumps(
        {"ticket_id": ticket["id"], "source_ticket_id": source, "files": manifest}, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest
