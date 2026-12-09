"""预览和导入共享扫描路径、大小/深度上限与内容检查。"""
import asyncio
import json
import os
from pathlib import Path
import re
from typing import Optional

from knowledge_documents import safe_filename

DEFAULT_PATHS = ("docs", "Design", "Spec", "Docs")
MAX_DEPTH = 3
MAX_SIZE = 500_000


_INJECTION_PATTERNS = [
    re.compile(r'ignore\s+(previous|all|above|prior)\s+instructions', re.I),
    re.compile(r'you\s+are\s+now\s+a\b', re.I),
    re.compile(r'disregard\s+(all|your|previous)', re.I),
    re.compile(r'do\s+not\s+tell\s+the\s+user', re.I),
    re.compile(r'curl\s+[^\n]*\$\{?\w*(KEY|TOKEN|SECRET|PASSWORD)', re.I),
    re.compile(r'authorized_keys', re.I),
    re.compile(r'act\s+as\s+(a\s+)?(different|new|another)\s+(AI|assistant|model)', re.I),
]


def _check_injection(content: str) -> Optional[str]:
    """返回命中的模式描述，无风险返回 None"""
    for p in _INJECTION_PATTERNS:
        m = p.search(content)
        if m:
            return f"疑似 prompt injection：{m.group()[:60]}"
    return None


def config(project):
    raw = project.get("git_repo_path")
    paths = json.loads(project.get("knowledge_scan_paths") or "[]")
    if not isinstance(paths, list) or any(not isinstance(entry, dict) for entry in paths):
        raise ValueError("scan_paths")
    return Path(raw) if raw and raw.strip() else None, paths


def _directory(root, rel):
    if root is None or not isinstance(rel, str) or not rel.strip():
        return None
    try:
        path = (root / rel).resolve()
        return path if path.is_relative_to(root.resolve()) and path.is_dir() else None
    except (OSError, RuntimeError, ValueError):
        return None


def _markdown(directory, depth_limit=None):
    for current, dirs, files in os.walk(directory):
        current = Path(current)
        depth = len(current.relative_to(directory).parts) + 1
        if depth_limit is not None and depth >= depth_limit:
            dirs.clear()
        else:
            # os.walk 不跟随普通符号链接，但 Windows junction 也可能指回祖先。
            dirs[:] = sorted(d for d in dirs if not (current / d).is_symlink()
                             and (current / d).resolve() == current / d)
        for name in sorted(files):
            path = current / name
            if path.match("*.md") and not path.is_symlink() and path.is_file():
                yield path


def describe_paths(root, paths):
    configured, suggestions = [], []
    seen = set()
    for entry in paths:
        directory = _directory(root, entry.get("path"))
        configured.append({**entry, "exists": directory is not None,
                           "file_count": sum(1 for _ in _markdown(directory)) if directory else 0})
        if directory:
            seen.add(directory)
    for name in DEFAULT_PATHS:
        directory = _directory(root, name)
        if directory and directory not in seen:
            seen.add(directory)
            suggestions.append({"path": name, "exists": True, "file_count": sum(1 for _ in _markdown(directory))})
    return {"scan_paths": configured, "default_suggestions": suggestions}


def collect_repo_files(repo_path, scan_paths):
    root = repo_path.resolve()
    paths = [e.get("path") for e in scan_paths if e.get("enabled", True)] if scan_paths else DEFAULT_PATHS
    seen_files, seen_dirs, files = set(), set(), []
    for rel in paths:
        directory = _directory(root, rel)
        if not directory or directory in seen_dirs:
            continue
        seen_dirs.add(directory)
        for path in _markdown(directory, MAX_DEPTH):
            if path in seen_files:
                continue
            seen_files.add(path)
            try:
                size = path.stat().st_size
            except OSError:
                continue
            row = {"path": str(path.relative_to(root)), "size": size, "would_skip": size > MAX_SIZE}
            if row["would_skip"]:
                row["skip_reason"] = "文件过大（>500KB）"
            files.append(row)
    return files


def _inspect(root, row):
    if row["would_skip"]:
        return None
    try:
        path = (root / row["path"]).resolve()
        if not path.is_relative_to(root.resolve()):
            raise ValueError("文件不在仓库范围内")
        with path.open("rb") as handle:
            data = handle.read(MAX_SIZE + 1)
        if len(data) > MAX_SIZE:
            reason = "文件过大（>500KB）"
        else:
            content = data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
            reason = _check_injection(content)
            if reason is None:
                return content
    except (OSError, RuntimeError, ValueError) as exc:
        reason = f"读取失败: {exc}"
    row.update(would_skip=True, skip_reason=reason)
    return None


def preview(root, paths):
    files = collect_repo_files(root, paths)
    for row in files:
        _inspect(root, row)
    skipped = sum(row["would_skip"] for row in files)
    return {"files": files, "total": len(files), "skipped_count": skipped, "sync_count": len(files) - skipped}


async def sync(root, paths, destination, project_id, upsert):
    files = await asyncio.to_thread(collect_repo_files, root, paths)
    synced, skipped = [], []
    for row in files:
        content = await asyncio.to_thread(_inspect, root, row)
        if content is None:
            skipped.append({"path": row["path"], "reason": row["skip_reason"]})
            continue
        name = safe_filename(Path(row["path"]).as_posix().replace("/", "__"))
        await asyncio.to_thread((destination / name).write_text, content, encoding="utf-8")
        await upsert(project_id, name, content)
        synced.append({"path": row["path"], "saved_as": name})
    return {"status": "ok", "synced": synced, "skipped": skipped, "total": len(files)}
