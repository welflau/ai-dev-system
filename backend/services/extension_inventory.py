"""项目扩展页共用的路径、Markdown 头字段和客户端视图。"""
import json
import logging

import plugin_scanner
import re
from pathlib import Path

CLIENTS = ("cursor", "claude", "codebuddy", "workbuddy")


def workspace_roots(row):
    row = row or {}
    roots = [row["git_repo_path"]] if row.get("git_repo_path") else []
    try:
        extra = json.loads(row.get("extra_paths") or "[]")
    except (ValueError, TypeError):
        extra = []
    if isinstance(extra, list):
        roots.extend(p["path"] for p in extra if isinstance(p, dict) and isinstance(p.get("path"), str) and p["path"])
    return list(dict.fromkeys(map(Path, roots)))


def markdown_fields(text):
    fields = {}
    if text.startswith("---") and (end := text.find("\n---", 3)) != -1:
        for line in text[3:end].splitlines():
            if match := re.match(r"^([\w-]+)\s*:\s*(.+)$", line.strip()):
                fields[match[1]] = match[2].strip().strip('"\'')
    body = re.sub(r"^---[\s\S]*?---\r?\n?", "", text, count=1).strip()
    return fields, body


def group_views(groups):
    """按来源统计总数；CLI 是同一批条目的筛选视图。"""
    rows = [row for group in groups.values() for row in group]
    views = {cli: [r for r in rows if r.get("cli") == cli] for cli in CLIENTS}
    indexed = {**groups, **views}
    return {**indexed, "all": rows, "counts": {**{k:len(v) for k,v in indexed.items()}, "total":len(rows)}}


def active_plugins():
    """单个插件的清单字段缺失时仍返回其余来源；扫描器不可用时保留已读内容。"""
    try:
        for row in plugin_scanner.iter_active_plugins():
            if isinstance(row, dict) and all(row.get(key) for key in ("path", "name", "cli")):
                yield {**row, "marketplace": row.get("marketplace", "")}
    except Exception as exc:
        logging.getLogger(__name__).debug("读取已启用插件清单失败: %s", exc)
