"""项目卡片封面：先查本地文件，再按项目批量查询历史截图。"""
import asyncio
import logging
import os
import subprocess
import time
from pathlib import Path
from urllib.parse import quote
from app_runtime.background_commands import run_background

from repositories import project_previews

logger = logging.getLogger(__name__)
DISK_PATTERNS = (
    "public/brand/*cover*.png",
    "public/brand/*cover*.jpg",
    "public/brand/*cover*.webp",
    "docs/Reqs/*/*/screenshots/*.png",
    "docs/*/*/screenshots/*.png",
    "docs/*/screenshots/*.png",
    "Docs/screenshots/*.png",
    "tests/screenshots/*.png",
    "screenshots/*.png",
    "Saved/AutoScreenshot.png",
    "Saved/Screenshots/*/*.png",
    "Saved/Automation/Screenshots/*.png",
    "frontend/src/assets/keyframe-default-first.png",
)

def _newest(files, *, skip_temp=False):
    best = None
    latest = None
    for path in files:
        if skip_temp and path.name.startswith("_tmp_"):
            continue
        try:
            stat = path.stat()
            if stat.st_size <= 1500 or not path.is_file():
                continue
        except OSError:
            continue
        if latest is None or stat.st_mtime_ns > latest:
            best, latest = path, stat.st_mtime_ns
    return best


def _raw(pid, path):
    return f"/api/projects/{pid}/git/file-raw?path={quote(path)}"


def _disk(pid, root, base):
    if root and root.is_dir():
        for pattern in DISK_PATTERNS:
            best = _newest(root.glob(pattern), skip_temp=True)
            if best:
                return _raw(pid, best.relative_to(root).as_posix())
    best = _newest((base / "chat_images" / "ue_screenshots" / pid).glob("*.png"))
    if best:
        return f"/api/projects/{pid}/screenshots/{quote(best.name)}"


def _git(pid, root):
    if not root or not (root / ".git").is_dir() or (root / "Engine").is_dir():
        return None
    result = run_background(
        ["git", "log", "--all", "-n", "15", "--pretty=format:", "--name-only", "--", "*screenshots/*.png"],
        cwd=root, capture_output=True, text=True, errors="replace", timeout=0.8,
    )
    if result.returncode == 0:
        for line in result.stdout.splitlines():
            path = line.strip().replace("\\", "/")
            if path and "placeholder" not in path:
                return _raw(pid, path)


def _scan(paths, finder, *args):
    found = {}
    for pid, root in paths.items():
        try:
            url = finder(pid, root, *args)
        except (OSError, subprocess.SubprocessError) as error:
            logger.debug("项目 %s 封面读取失败: %s", pid, error)
            continue
        if url:
            found[pid] = url
    return found


async def attach(store, projects, *, repo_path, base, cache, ttl):
    items = [dict(project) for project in projects]
    pending, found = {}, {}
    now = time.monotonic()
    for item in items:
        pid = item["id"]
        raw = repo_path(item)
        root = Path(os.path.abspath(raw)) if raw else None
        entry = cache.get(pid)
        if entry and entry[1] == root and now - entry[0] <= ttl:
            found[pid] = entry[2]
        else:
            pending[pid] = root
    if pending:
        found.update(await asyncio.to_thread(_scan, pending, _disk, base))
        missing = [pid for pid in pending if pid not in found]
        if missing:
            try:
                history = await project_previews.historical_paths(store, missing)
                found.update({pid: _raw(pid, path) for pid, path in history.items()})
            except Exception as error:
                logger.debug("跳过历史截图查询: %s", error)
            git_roots = {pid: pending[pid] for pid in missing if pid not in found}
            if git_roots:
                found.update(await asyncio.to_thread(_scan, git_roots, _git))
        for pid, root in pending.items():
            cache[pid] = (now, root, found.get(pid))
    for item in items:
        item["preview_image"] = found.get(item["id"])
    return items
