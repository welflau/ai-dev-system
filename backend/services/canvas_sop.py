"""Read-only projection of the effective ticket SOP for the project canvas."""
import logging

from pipeline_view import _get_next_status
from repositories.projects import decode_trait_json
from sop.loader import compose_sop, load_sop

logger = logging.getLogger(__name__)


def effective_sop(ticket):
    ticket = ticket or {}
    try:
        traits = decode_trait_json(ticket.get("traits") or "[]")
        if isinstance(traits, list) and traits:
            return compose_sop(traits=traits, ticket_type=ticket.get("type"))
    except Exception as error:
        logger.warning("画布 SOP 组装失败（%s），使用默认 SOP: %s", ticket.get("id"), error)
    return load_sop("default_sop")


def project_sop(sop, ticket, items):
    stages = [stage for stage in sop.get("stages", []) if stage.get("id")]
    by_id = {stage["id"]: stage for stage in stages}
    by_trigger = {}
    for stage in stages:
        if stage.get("trigger_on"):
            by_trigger.setdefault(stage["trigger_on"], stage["id"])
    entry = next((s["id"] for s in stages if not s.get("branch_only")), None)
    edges, nodes, producers = [], [], {}
    current = (ticket or {}).get("status")
    latest = next((item for item in reversed(items) if item.get("to_status")), {})
    exact = latest.get("_stage") if latest.get("_stage_exact") and latest.get("to_status") == current else None
    running_ids = [s["id"] for s in stages if current and current == _get_next_status(s)]
    running = exact if exact in running_ids else (running_ids[0] if len(running_ids) == 1 else None)
    outcomes = {}
    for item in items:
        if item.get("to_status") == sop.get("entry_status", "pending") or item.get("action") == "phase_rewind":
            outcomes.clear()
            continue
        sid = item.get("_stage")
        if not item.get("_stage_exact") or sid not in by_id:
            continue
        stage = by_id[sid]
        target = item.get("to_status")
        if target and target == stage.get("success_status"):
            outcomes[sid] = "done"
        elif target and target == stage.get("reject_status"):
            outcomes[sid] = "failed"
        elif target and target == _get_next_status(stage):
            outcomes.pop(sid, None)

    for stage in stages:
        sid, cfg = stage["id"], stage.get("config") or {}
        inputs = [{"kind": spec["kind"], "required": spec.get("required", True)}
                  for spec in cfg.get("_consumes", []) if spec.get("kind")]
        outputs = [spec["kind"] for spec in cfg.get("_produces", []) if spec.get("kind")]
        ready = cfg.get("_ready_status") if cfg.get("_human_gate") else None
        status = outcomes.get(sid, "pending")
        if current and current == ready:
            status = "review"
        elif sid == running:
            status = "running"
        elif current and current == stage.get("reject_status"):
            status = "failed"
        elif current and current == stage.get("success_status"):
            status = "done"
        nodes.append({
            "id": sid, "name": stage.get("name") or sid, "status": status,
            "skill_id": cfg.get("skill_id"), "human_gate": bool(ready),
            "optional": bool(stage.get("optional")), "inputs": inputs, "outputs": outputs,
        })
        successor = by_trigger.get(stage.get("success_status"))
        if successor and successor != sid:
            edges.append({"from": sid, "to": successor, "kind": "next"})
        if stage.get("reject_status"):
            retry = by_trigger.get(stage["reject_status"]) or stage.get("reject_goto")
            if retry in by_id and retry != sid:
                edges.append({"from": sid, "to": retry, "kind": "rework"})
        for spec in inputs:
            producer = producers.get(spec["kind"])
            if producer:
                edges.append({"from": producer, "to": sid, "kind": "artifact",
                              "artifact": spec["kind"], "required": spec["required"]})
        for kind in outputs:
            producers[kind] = sid
    return {"name": sop.get("name"), "entry": entry, "stages": nodes, "edges": edges}
