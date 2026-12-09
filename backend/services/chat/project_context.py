"""按字符和文件数限制读取项目上下文，避免大仓库扫描阻塞聊天事件循环。"""
import asyncio
import logging
import os
from pathlib import Path

import config
from git_manager import git_manager
from project_traits import is_video_traits, parse_traits
from repositories import artifacts, requirements, tickets

log = logging.getLogger(__name__)
_VIDEO = ("README.md", "works/**/*.md", "docs/**/brief*.md", "docs/**/分镜*.md")
_SOFTWARE = ("README.md", "docs/**/REPORT.md", "docs/**/PRD.md", "docs/**/architecture.md",
             "docs/**/deploy.md", "index.html", "docs/**/test-report.md")


def _read(path, limit, *, video=False):
    try:
        with path.open(encoding="utf-8", errors="replace") as stream:
            text = stream.read(max(limit + 1, 500 if video else 0))
    except OSError:
        log.debug("项目上下文跳过不可读文档 %s", path, exc_info=True)
        return None
    if video and ("网页 MVP" in text[:500] or "Next.js" in text[:500]):
        return None
    return text[:limit] + "\n...(truncated)" if len(text) > limit else text


def load_knowledge(project_id: str, global_limit: int = 2000, project_limit: int = 3000) -> str:
    groups = []
    for directory, title, remaining in ((config.BASE_DIR / "docs", "全局规范", global_limit),
                                        (config.BASE_DIR / "projects" / project_id / "docs", "项目文档", project_limit)):
        parts = []
        for path in sorted(directory.glob("*.md")):
            if remaining <= 0:
                break
            text = _read(path, remaining)
            if text is not None:
                parts.append(f"#### {path.name}\n{text}")
                remaining -= len(text)
        if parts:
            groups.append(f"### {title}\n" + "\n\n".join(parts))
    return "\n\n".join(groups)


def _tree(root):
    files = []
    for parent, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d != ".git")
        for name in sorted(names):
            if name == ".git":
                continue
            path = Path(parent) / name
            try:
                files.append(f"{path.relative_to(root)} ({path.stat().st_size}B)")
            except OSError:
                continue
            if len(files) == 100:
                return "\n".join(sorted(files))
    return "\n".join(sorted(files)) or "（空仓库）"


def _docs(root, video):
    seen, parts, remaining = set(), [], 8000
    for pattern in (_VIDEO if video else _SOFTWARE):
        for path in root.glob(pattern):
            if remaining <= 0:
                return "\n\n".join(parts)
            if path in seen or not path.is_file() or not path.resolve().is_relative_to(root):
                continue
            seen.add(path)
            text = _read(path, remaining, video=video)
            if text is not None:
                parts.append(f"### {path.relative_to(root)}\n```\n{text}\n```")
                remaining -= len(text)
    return "\n\n".join(parts) or "（暂无文档）"


def _disk(project_id, video):
    tree, docs = "", ""
    try:
        root = git_manager._repo_path(project_id).resolve()
        if root.is_dir():
            tree, docs = _tree(root), _docs(root, video)
    except (OSError, RuntimeError) as exc:
        tree = f"（读取文件树失败: {exc}）"
    return tree, docs, load_knowledge(project_id)


async def build(store, project_id, project):
    reqs = await requirements.recent_for_chat(store, project_id)
    stats = await tickets.count_by_status(store, project_id)
    parts = [f"{t['status']}: {t['count']}" for t in stats]
    total = sum(t["count"] for t in stats)
    recent = await artifacts.recent_for_chat(store, project_id)
    tree, docs, knowledge = await asyncio.to_thread(_disk, project_id, is_video_traits(parse_traits(project.get("traits"))))
    return {
        "recent_requirements": reqs,
        "ticket_summary": f"共 {total} 个工单 — " + ", ".join(parts) if total else "暂无工单",
        "file_tree": tree, "key_files_content": docs, "knowledge_content": knowledge,
        "artifacts_summary": "\n".join(f"- [{a['type']}] {a['name'] or a['path'] or '未命名'} ({a['created_at'][:16]})"
                                       for a in recent) or "暂无产物",
    }
