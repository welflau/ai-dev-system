"""Bounded breadth per directory for the lazy repository tree."""
import os
import logging
from pathlib import Path

logger = logging.getLogger("api.repos")


def _has_children(path: str) -> bool:
    """目录里有没有东西（决定要不要渲染展开箭头）。
    用 scandir 取第一个就返回，不递归 —— UE 的 Content 目录不能数全。"""
    try:
        with os.scandir(path) as it:
            for e in it:
                if not e.name.startswith("."):
                    return True
    except (PermissionError, OSError):
        return False
    return False


def scan(target, rel_base, depth, limit):
    def _scan(d: Path, rel: str, cur_depth: int) -> tuple[list, bool, int]:
        try:
            with os.scandir(d) as iterator:
                items = list(iterator)
        except (PermissionError, OSError) as e:
            logger.debug("扫描目录失败 %s: %s", d, e)
            return [], False, 0

        # 先分好目录/文件（带上标记一起排），后面就不用再问一次 is_dir ——
        # 在网络盘 / 大目录上每次 is_dir 都是一次 stat
        dirs, files = [], []
        for it in items:
            if it.name.startswith(".") or it.name == "__pycache__":
                continue
            try:
                is_dir = it.is_dir(follow_symlinks=False)
            except OSError:
                continue
            (dirs if is_dir else files).append(it)

        dirs.sort(key=lambda x: x.name.lower())
        files.sort(key=lambda x: x.name.lower())
        # 目录在前、文件在后，和前端 renderFileTree 的排序一致
        ordered = [(it, True) for it in dirs] + [(it, False) for it in files]
        total = len(ordered)
        truncated = total > limit
        ordered = ordered[:limit]

        out = []
        for it, is_dir in ordered:
            child_rel = f"{rel}/{it.name}" if rel else it.name
            if is_dir:
                node = {
                    "name": it.name,
                    "path": child_rel,
                    "type": "directory",
                    "has_children": _has_children(it.path),
                }
                if cur_depth < depth:
                    sub, sub_trunc, _ = _scan(Path(it.path), child_rel, cur_depth + 1)
                    node["children"] = sub
                    if sub_trunc:
                        node["truncated"] = True
                out.append(node)
            else:
                try:
                    size = it.stat().st_size
                except OSError:
                    size = 0
                out.append({
                    "name": it.name, "path": child_rel, "type": "file", "size": size,
                })
        return out, truncated, total
    return _scan(target, rel_base, 1)
