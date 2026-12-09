"""把导演工单的素材映射为鼠鼠工具 H3 的两种 multipart 任务。"""
from pathlib import Path

from cloud_video.client import ASPECT_RATIOS, TASK_MULTI_REF, TASK_T2V, CloudVideoError, CloudVideoFile

RATIOS = {s.split()[0]: s for s in ASPECT_RATIOS}
_RES = {"480p": "0.4", "768p": "1", "1080p": "2"}
_IMAGES = {".jpg", ".jpeg", ".png", ".webp"}
_AUDIO = {".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac"}


def native_resolution(value: str) -> str:
    value = value.strip().lower()
    return "768p" if value in ("720", "720p") else value


def _paths(ctx, key):
    value = ctx.get(key)
    if value is None or value == "":
        return []
    paths = [value] if isinstance(value, str) else value
    if not isinstance(paths, list) or any(not isinstance(p, str) or not p.strip() for p in paths):
        raise CloudVideoError(f"H3 的 {key} 需要本地素材路径")
    return paths


def _file(root, field, raw):
    if not isinstance(raw, str) or "://" in raw or raw.startswith(("//", "\\\\")):
        raise CloudVideoError(f"H3 的 {field} 需要项目内的本地文件，不能传 URL 或网络路径")
    try:
        path = (root / raw).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise CloudVideoError(f"H3 的 {field} 在项目中找不到文件：{raw}")
        audio = field.startswith("ref_audio_")
        if path.suffix.lower() not in (_AUDIO if audio else _IMAGES):
            raise CloudVideoError(f"H3 的 {field} 不支持该文件格式：{path.name}")
        if not audio and path.stat().st_size > 100 * 1024 * 1024:
            raise CloudVideoError(f"H3 单张参考图不能超过 100 MB：{path.name}")
        return CloudVideoFile.from_path(field, path)
    except (OSError, ValueError) as exc:
        raise CloudVideoError(f"H3 无法读取 {field} 的本地文件") from exc


def build_request(ctx, *, duration, ratio, resolution):
    if ctx.get("sound") is not None:
        raise CloudVideoError("H3 没有 sound 开关；参考音频用 ref_audio，不能用它保证成片有旁白或无声")
    first, last = ctx.get("first_frame"), ctx.get("last_frame")
    images, audio = _paths(ctx, "ref_images"), _paths(ctx, "ref_audio")
    if (images or audio) and (first or last):
        raise CloudVideoError("H3 首尾帧与多参考是两种任务，不能混用")
    if last and not first:
        raise CloudVideoError("H3 传 last_frame 时必须同时提供 first_frame")
    if (audio and not images) or len(images) > 6 or len(audio) > 3:
        raise CloudVideoError("H3 多参考需要 1–6 张图，可附 0–3 段参考音频")
    res = _RES.get(resolution.lower())
    if not res or (images and res == "2"):
        raise CloudVideoError("H3 支持 480p、768p（720p 档）和 1080p；多参考不支持 1080p")
    if not 4 <= duration <= 15 or (last and res == "2" and duration > 10):
        raise CloudVideoError("H3 时长须为 4–15 秒；1080p 首尾帧最长 10 秒")
    if ratio not in RATIOS:
        raise CloudVideoError(f"H3 不支持画幅 {ratio}，允许：{', '.join(RATIOS)}")
    fields = [(k, p) for k, p in (("first_frame", first), ("last_frame", last)) if p]
    fields.extend((f"ref_{i}", p) for i, p in enumerate(images))
    fields.extend((f"ref_audio_{i}", p) for i, p in enumerate(audio))
    root = Path(ctx["repo_path"]).resolve()
    return dict(task_name=TASK_MULTI_REF if images else TASK_T2V, duration=duration,
                aspect_ratio=RATIOS[ratio], resolution=res,
                files=[_file(root, field, raw) for field, raw in fields])
