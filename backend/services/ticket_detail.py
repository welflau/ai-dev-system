"""Assemble a ticket drawer including its gate, history and synthetic artifacts."""
import asyncio
from models import STATUS_LABELS
from optional_effects import best_effort
from repositories import artifacts as artifact_repo, subtasks as subtask_repo, tickets as ticket_repo
from repositories import direct_tickets, requirements as requirement_repo, ticket_logs as ticket_logs_repo
from services.ticket_gate import _parse_ticket_result, _posix_rel, collect_ticket_output_files
from services.trial_review import can_finish
from services import lightai_pause
from utils import now_iso


def _synthetic_output_artifacts(paths: list) -> list:
    now = now_iso()
    rows = []
    for i, path in enumerate(paths or []):
        rel = _posix_rel(path)
        if not rel:
            continue
        name = rel.rsplit("/", 1)[-1]
        rows.append({
            "id": f"SYN-OUT-{i}",
            "type": "file",
            "kind": "",
            "name": name,
            "path": rel,
            "content": None,
            "metadata": None,
            "created_at": now,
        })
    return rows


async def detail(db, project_id, ticket_id, ticket, load_gate, *, finalize=True):
    # 终态但 OpenSpec 停在 applied/proposed：后台软收尾 Verify→Archive（不阻塞响应）
    with best_effort("schedule OpenSpec finalization"):
        _st = ticket.get("status") or ""
        _os = (ticket.get("openspec_stage") or "").strip()
        if finalize and _st in ("testing_done", "deployed", "done") and _os in ("proposed", "applied", "verified"):
            from orchestrator import orchestrator as _orch
            asyncio.create_task(_orch._finalize_openspec_after_done(project_id, ticket_id))

    subtasks = await subtask_repo.for_ticket(db, ticket_id)
    logs = await ticket_logs_repo.recent_for_ticket(db, project_id, ticket_id)

    # 产物
    artifacts = await artifact_repo.for_ticket(db, ticket_id)

    # 子工单
    child_tickets = await ticket_repo.children(db, ticket_id)
    for ct in child_tickets:
        ct["status_label"] = STATUS_LABELS.get(ct["status"], ct["status"])

    ticket["status_label"] = STATUS_LABELS.get(ticket["status"], ticket["status"])

    req = await requirement_repo.get_for_project(db, project_id=project_id, requirement_id=ticket["requirement_id"]) if ticket.get("requirement_id") else None
    branch_name = (req or {}).get("branch_name")
    source_message = await direct_tickets.source_message(db, project_id, ticket)
    if ticket.get("source_message_id"):
        ticket["source_message_id"] = (source_message or {}).get("message_id")
        ticket["source_session_id"] = (source_message or {}).get("session_id")

    ticket_result = _parse_ticket_result(ticket)
    pending_gate = await load_gate(project_id, ticket_id, ticket=ticket)
    if pending_gate:
        pending_gate = {**pending_gate, "can_finish_trial": await can_finish(db, ticket, pending_gate, artifacts)}
    output_files = collect_ticket_output_files(
        artifacts=artifacts, result=ticket_result, pending_gate=pending_gate,
    )
    if pending_gate and not pending_gate.get("preview_paths") and output_files:
        pending_gate["preview_paths"] = output_files
    existing_paths = {_posix_rel((a or {}).get("path")) for a in (artifacts or [])}
    extra_files = [p for p in output_files if p not in existing_paths]
    if extra_files:
        artifacts = list(artifacts or []) + _synthetic_output_artifacts(extra_files)

    return {
        **ticket,
        "provider_pause":await lightai_pause.current(db,project_id,ticket),
        "branch_name": branch_name,
        "source_message": source_message,
        "subtasks": subtasks,
        "logs": logs,
        "artifacts": artifacts,
        "child_tickets": child_tickets,
        "pending_gate": pending_gate,
        "output_files": output_files,
    }
