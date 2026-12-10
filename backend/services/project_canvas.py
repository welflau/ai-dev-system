"""从工单时间轴、产物登记和生成任务派生只读视图，不触发工单详情的收尾逻辑。"""
import asyncio
import json
from pathlib import Path
from urllib.parse import urlsplit

from repositories import project_canvas as repo
from services import canvas_attachments, ticket_timeline, lightai_pause


async def overview(store, pid, history):
    data = await repo.overview(store, pid, history)
    if data is None:
        return None
    for ticket in data["tickets"]:
        if ticket["status"]=="blocked":
            ticket["provider_pause"] = await lightai_pause.current(store,pid,ticket)
    try:
        data["attachments"] = await asyncio.to_thread(canvas_attachments.list_documents, data["project"], data["requirements"])
    except (OSError, RuntimeError):
        data.update(attachments=[], attachments_unavailable=True)
    data["project"].pop("git_repo_path", None)
    for req in data["requirements"]:
        req.pop("description", None)
    return data


def _relative(value):
    p = str(value or "").replace("\\", "/").strip()
    if not p or ":" in p or any(ord(ch) < 32 for ch in p) or any(v.lower() in ("", ".", "..", ".git") for v in p.split("/")):
        return ""
    return p


def _output_aliases(assets):
    # 将执行日志中的技能输出路径映射到同单、同技能明确登记的文件；重试出现歧义时保留原引用。
    aliases = {}
    for a in assets:
        raw = a.pop("metadata", None)
        try:
            meta = json.loads(raw) if isinstance(raw, str) else raw
        except ValueError:
            continue
        if not isinstance(meta, dict):
            continue
        source, target = _relative(meta.get("rel_path_in_skill_output")), _relative(a.get("path"))
        skill = meta.get("skill_id")
        if source and target and isinstance(skill, str) and skill:
            aliases.setdefault((skill, source), set()).add(target)
    return {key:next(iter(paths)) for key,paths in aliases.items() if len(paths)==1}


def _timeline_records(rows, pid, tid, aliases=None):
    events, files, previews = [], {}, {}
    for item in rows:
        if not item.get("id") or item.get("ticket_id") != tid or item.get("project_id") not in (None, pid):
            continue
        action = item.get("action") or ""
        evidence = []
        detail = item.get("_detail") or {}
        detail = detail if isinstance(detail, dict) else {}
        skill = detail.get("skill_id")
        for paths, check_suffix in ((item.get("_media_paths"),False), (item.get("_report_files"),False),
                                    (detail.get("outputs"),True), (detail.get("file_paths"),False)):
            if not isinstance(paths, list):
                continue
            for raw in paths:
                if isinstance(raw,dict):
                    raw = raw.get("path")
                path = _relative(raw) if isinstance(raw,str) else ""
                if isinstance(skill,str):
                    path = (aliases or {}).get((skill,path),path)
                if check_suffix and not Path(path).suffix:
                    continue  # 某些非文件步骤只返回逻辑产物名。
                if path:
                    files.setdefault(path, {"path": path, "source": item["id"]})
                    if path not in evidence:
                        evidence.append(path)
        url = item.get("_preview_url") or ""
        if isinstance(url, str):
            try:
                parsed = urlsplit(url)
                path = parsed.path if not (parsed.scheme or parsed.netloc or parsed.query or parsed.fragment) else ""
            except ValueError:
                path = ""
            if path.startswith(f"/api/projects/{pid}/preview/") and "%" not in path and _relative(path[1:]):
                previews.setdefault(path, item["id"])
        if (not action or not (evidence or action.startswith(("openspec_", "video_gate_"))
                or item.get("from_status") or item.get("to_status") or item.get("level") in ("warn", "warning", "error"))):
            continue
        events.append({"id": item["id"], "action": action, "stage": item.get("_stage") or "",
            "stage_name": item.get("_stage_name") or "", "exact": bool(item.get("_stage_exact")),
            "agent": item.get("agent_type"), "from_status": item.get("from_status"), "to_status": item.get("to_status"),
            "files": evidence, "level": item.get("level"), "created_at": item.get("created_at")})
    return events, list(files.values()), [{"path": p, "source": k} for p,k in previews.items()]


async def detail(store, pid, tid, history):
    t = await repo.ticket(store, pid, tid, history)
    if not t:
        return None
    t["provider_pause"] = await lightai_pause.current(store,pid,t)
    timeline, artifacts, jobs = await asyncio.gather(ticket_timeline.view(store, tid, include_sop=True), repo.outputs(store, pid, tid),
                                                    repo.jobs(store, pid, tid))
    events, files, previews = _timeline_records(timeline["timeline"], pid, tid, _output_aliases(artifacts))
    # 任务的落盘路径可能是绝对路径，只公开已绑定项目内的相对结果，不回传外部目录或供应商 URL。
    if any(j.get("result_path") for j in jobs):
        from repositories.projects import find_repo_location
        from git_manager import PROJECTS_DIR
        project = await find_repo_location(store, pid)
        root = Path((project or {}).get("git_repo_path") or PROJECTS_DIR / pid).resolve()
        for j in jobs:
            raw = j.pop("result_path", None)
            if not raw:
                continue
            try:
                path = (root / raw).resolve().relative_to(root).as_posix()
                if _relative(path):
                    j["result_path"] = path
            except (OSError, ValueError, RuntimeError):
                pass
    return {"ticket": t, "sop": timeline.get("sop"), "events": events, "artifacts": artifacts,
            "files": files, "previews": previews, "jobs": jobs}
