"""读取工单规格文件、历史快照并生成项目层覆盖率视图。"""
import asyncio
import re
from pathlib import Path

from capability_check import _short_ticket_id
from repositories import openspec


def _directory(repo, tid):
    if not repo:
        return None
    root = Path(repo).resolve()
    name = _short_ticket_id(tid)
    if not re.fullmatch(r"c-[A-Za-z0-9_]+", name):
        return None
    path = root / "openspec" / "changes" / name
    return path if path.resolve() == path and path.is_dir() else None


def _documents(path):
    files = {}
    for md in sorted(path.rglob("*.md")):
        try:
            if not md.resolve().is_relative_to(path) or not md.is_file():
                continue
            rel = md.relative_to(path).as_posix()
            key = rel.replace("/", "_").replace(".md", "") if "/" in rel else md.stem.lower()
            with md.open("rb") as stream:
                raw = stream.read(512 * 1024 + 1)
            files[key] = {"path": rel, "content": raw[:512 * 1024].decode("utf-8", errors="replace"),
                          "truncated": len(raw) > 512 * 1024}
        except OSError:
            continue
    return files


def _locations(repo, tid):
    """只认本工单的准确目录名或 CLI 的日期前缀，不用短 ID 子串猜归属。"""
    if not repo or not Path(repo).is_dir():
        return {"initialized": False, "files": {}, "archives": [], "location": "repo_unavailable"}
    root = Path(repo).resolve()
    active = _directory(repo, tid)
    name = _short_ticket_id(tid)
    archives = []
    for base in (root / "openspec/changes/archive", root / "openspec/archive"):
        if base.resolve() != base or not base.is_dir() or not re.fullmatch(r"c-[A-Za-z0-9_]+", name):
            continue
        for path in sorted(base.iterdir(), reverse=True):
            if (re.fullmatch(r"(?:\d{4}-\d{2}-\d{2}-)?" + re.escape(name), path.name)
                    and path.resolve() == path and path.is_dir()):
                archives.append({"path": path.relative_to(root).as_posix(), "files": _documents(path)})
    return {"initialized": active is not None, "files": _documents(active) if active else {},
            "archives": archives, "location": "active" if active else "missing"}


async def spec(store, project_id, ticket_id, repo):
    row = await openspec.ticket_stage(store, project_id, ticket_id)
    result = (await asyncio.to_thread(_locations, repo, ticket_id) if row else
              {"initialized": False, "files": {}, "archives": [], "location": "missing"})
    return {"ticket_id": ticket_id, **result, "openspec_stage": row["openspec_stage"] if row else None}


def _backups(repo, tid):
    path = _directory(repo, tid)
    result = {}
    for md in path.glob("specs.v*.md") if path else ():
        try:
            if md.resolve().is_relative_to(path) and md.is_file():
                result[int(md.stem.removeprefix("specs.v"))] = md.read_text(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            continue
    return result


async def versions(store, project_id, ticket_id, repo):
    if not await openspec.ticket_stage(store, project_id, ticket_id):
        return {"ticket_id": ticket_id, "versions": []}
    rows = await openspec.versions(store, project_id, ticket_id)
    backups = await asyncio.to_thread(_backups, repo, ticket_id) if repo else {}
    found = set()
    result = []
    for row in rows:
        v = row["version"]
        found.add(v)
        result.append({"version": v, "change_summary": row["change_summary"] or "", "created_at": row["created_at"],
                       "content": row["content"] if row["content"] is not None else backups.get(v, "")})
    for v in backups.keys() - found:
        result.append({"version": v, "change_summary": f"v{v}（文件备份）", "created_at": "", "content": backups[v]})
    return {"ticket_id": ticket_id, "versions": sorted(result, key=lambda entry: entry["version"])}


async def stats(store, project_id):
    row = await openspec.coverage(store, project_id)
    total = row["total"]
    if not total:
        return {"total": 0, "openspec": {}, "superpowers": {}, "harness": {}}
    def pct(key):
        return round(row[key] / total * 100)
    return {
        "total": total,
        "openspec": {**{key: row[key] for key in ("proposed", "verified", "archived")}, "coverage_pct": pct("spec_count")},
        "superpowers": {"activated": row["activated"], "coverage_pct": pct("activated")},
        "harness": {"done": row["done"], "changed": row["changed"], "done_pct": pct("done")},
    }
