"""工单抽屉、时间轴共用的视频确认卡和产物路径。"""
from ticket_stages import stage_is_ready
import json
import logging
from pathlib import Path

from repositories import chat_cards, projects as project_repo, tickets as ticket_repo

logger = logging.getLogger(__name__)


def _posix_rel(path) -> str:
    return str(path or "").replace("\\", "/").strip().lstrip("./")


def _gate_matches_ticket(data: dict | None, ticket_id: str) -> bool:
    if not isinstance(data, dict):
        return False
    gid = str(data.get("ticket_id") or "")
    if gid and ticket_id and gid != ticket_id:
        return False
    return True


def _gate_paths(data: dict | None) -> list:
    if not isinstance(data, dict):
        return []
    paths = [p for p in (data.get("preview_paths") or []) if p]
    for item in data.get("preview_urls") or []:
        if isinstance(item, dict) and item.get("path"):
            paths.append(item["path"])
    return paths


def _paths_have_video_clip(paths) -> bool:
    for p in paths or []:
        s = str(p or "").replace("\\", "/").lower()
        if s.endswith(".mp4") or s.endswith(".webm"):
            return True
    return False


def _gate_fits_status(data: dict | None, status: str) -> bool:
    """试片确认卡必须带 mp4；别的阶段的旧卡不能拿来充数。"""
    if not isinstance(data, dict):
        return False
    if str(status or "") == "director_clip_trial_ready":
        return _paths_have_video_clip(_gate_paths(data))
    return True


def collect_ticket_output_files(
    *,
    artifacts=None,
    result=None,
    pending_gate=None,
    ticket_id: str = "",
) -> list:
    """工单可点开的产物路径：确认卡 preview > result > artifacts 表。"""
    paths: list = []
    seen = set()

    def add(raw) -> None:
        s = _posix_rel(raw)
        if not s or s.endswith(".ads-waiting-human.json") or s in seen:
            return
        seen.add(s)
        paths.append(s)

    gate = pending_gate if isinstance(pending_gate, dict) else {}
    if not _gate_matches_ticket(gate, ticket_id):
        gate = {}
    for p in gate.get("preview_paths") or []:
        add(p)
    for item in gate.get("preview_urls") or []:
        if isinstance(item, dict):
            add(item.get("path"))

    result = result if isinstance(result, dict) else {}
    waiting = result.get("waiting_human") if isinstance(result.get("waiting_human"), dict) else {}
    if not _gate_matches_ticket(waiting, ticket_id):
        waiting = {}
    for p in (waiting or {}).get("preview_paths") or []:
        add(p)
    for art in result.get("artifacts") or []:
        if isinstance(art, dict):
            add(art.get("path"))
    for out in result.get("outputs") or []:
        s = _posix_rel(out)
        if not s:
            continue
        if s.startswith(("works/", "artifacts/", "docs/")):
            add(s)
        elif "/" in s:
            add("works/" + s)
        else:
            add(s)

    for art in artifacts or []:
        if isinstance(art, dict):
            add(art.get("path"))
    return paths[:30]


def _parse_ticket_result(ticket: dict) -> dict:
    raw = (ticket or {}).get("result")
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except (json.JSONDecodeError, TypeError):
            return {}
    return {}


_READY_GATE_TITLES = {
    "director_brief_ready": "确认 Mode 与简报",
    "director_script_ready": "确认讲稿与拆解",
    "director_visual_ready": "确认人物与音色",
    "director_clip_trial_ready": "确认试生成片段",
}


def _normalize_pending_gate(raw: dict, ticket: dict | None) -> dict:
    data = dict(raw or {})
    data["type"] = data.get("type") or "confirm_video_gate"
    data["waiting_human"] = True
    data["_state"] = "pending"
    if ticket:
        data["ticket_id"] = data.get("ticket_id") or ticket.get("id") or ""
        data["project_id"] = data.get("project_id") or ticket.get("project_id") or ""
        status = str(ticket.get("status") or "")
        if not data.get("title"):
            data["title"] = _READY_GATE_TITLES.get(status, "确认当前制作产物")
    data.setdefault("title", "确认当前制作产物")
    data.setdefault("summary", "")
    data.setdefault("preview_paths", [])
    data.setdefault("preview_urls", [])
    data.setdefault("work_slug", "")
    return data


async def _chat_pending_video_gate(store, project_id: str, ticket_id: str):
    try:
        rows = await chat_cards.video_gates(store, project_id, ticket_id)
    except Exception as e:
        logger.debug("读取 pending gate 失败: %s", e)
        return None
    for row in rows or []:
        try:
            data = json.loads(row.get("action_data") or "{}")
        except (json.JSONDecodeError, TypeError):
            continue
        if not isinstance(data, dict):
            continue
        if str(data.get("ticket_id") or "") != ticket_id:
            continue
        state = str(row.get("action_state") or data.get("_state") or "pending")
        data["_message_id"] = row.get("id") or data.get("_message_id") or ""
        data["session_id"] = row.get("session_id") or data.get("session_id") or ""
        data["_state"] = state
        if state == "pending":
            return data
    return None


async def _gate_message_still_pending(store, message_id: str) -> bool:
    mid = str(message_id or "").strip()
    if not mid:
        return True
    try:
        row = await chat_cards.message_state(store, mid)
    except Exception:
        return True
    if not row:
        return True
    return str(row.get("action_state") or "pending") == "pending"


async def _gate_from_work_marker(store, project_id: str, ticket: dict | None):
    """CLI 人审卡常写在 works/<slug>/.ads-waiting-human.json，对话里可能没有。"""
    repo = str(await project_repo.get_repo_path(store, project_id) or "")
    if not repo:
        return None
    works = Path(repo) / "works"
    if not works.is_dir():
        return None
    tid = str((ticket or {}).get("id") or "")
    status = str((ticket or {}).get("status") or "")
    markers = sorted(
        works.glob("*/.ads-waiting-human.json"),
        key=lambda p: p.stat().st_mtime, reverse=True,
    )
    for path in markers:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        if not isinstance(data, dict) or not data.get("waiting_human"):
            continue
        if not _gate_matches_ticket(data, tid):
            continue
        if tid and not str(data.get("ticket_id") or ""):
            continue
        if not _gate_fits_status(data, status):
            continue
        if not await _gate_message_still_pending(store, data.get("_message_id") or ""):
            continue
        return _normalize_pending_gate(data, ticket)
    return None


async def load_ticket_pending_gate(store, project_id: str, ticket_id: str, ticket=None):
    """工单抽屉的人审卡。对话里有 pending 卡优先；没有时，*_ready 工单从 result / 工作包标记合成。"""
    if not project_id or not ticket_id or (ticket or {}).get("status") == "testing_done":
        return None
    chat_gate = await _chat_pending_video_gate(store, project_id, ticket_id)
    if chat_gate:
        return chat_gate
    if ticket is None:
        try:
            ticket = await ticket_repo.get_for_project(store, ticket_id=ticket_id, project_id=project_id)
        except Exception:
            ticket = None
    status = str((ticket or {}).get("status") or "")
    if not stage_is_ready(status):
        return None
    result = _parse_ticket_result(ticket or {})
    waiting = result.get("waiting_human") if isinstance(result.get("waiting_human"), dict) else {}
    if (
        _gate_matches_ticket(waiting, ticket_id)
        and _gate_fits_status(waiting, status)
        and (waiting.get("waiting_human") or waiting.get("preview_paths") or waiting.get("title"))
        and await _gate_message_still_pending(store, waiting.get("_message_id") or "")
    ):
        return _normalize_pending_gate(waiting, ticket)
    disk = await _gate_from_work_marker(store, project_id, {**ticket, "id": ticket_id})
    if disk:
        return disk
    files = collect_ticket_output_files(result=result, ticket_id=ticket_id)
    if status == "director_clip_trial_ready" and not _paths_have_video_clip(files):
        return None
    if not files and not waiting:
        return None
    return _normalize_pending_gate({
        "title": _READY_GATE_TITLES.get(status, "确认当前制作产物"),
        "preview_paths": files,
    }, ticket)
