"""将项目的交付、工时、返工、澄清度和工单分布组成效率报表。"""
import json
import math
from statistics import mean

from repositories import efficiency, projects


def _average(samples):
    return round(float(mean(samples)), 1) if samples else None


def _probe_score(content):
    try:
        data = json.loads(content or "{}")
    except (TypeError, ValueError, RecursionError):
        return None
    score = data.get("smart_probe_score") if isinstance(data, dict) else None
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        return None
    try:
        return score if math.isfinite(score) else None
    except OverflowError:
        return None


async def project_report(store, project_id):
    project = await projects.get_project(store, project_id)
    if project is None:
        return None
    req_stats = await efficiency.recent_requirements(store, project_id)
    completed_reqs = [r for r in req_stats if r["status"] == "completed" and r["completed_at"]]
    valid_days = [r["days"] for r in completed_reqs if r["days"] is not None]
    agent_time = await efficiency.agent_times(store, project_id)
    rework_rank = await efficiency.rework_counts(store, project_id)
    artifacts = await efficiency.probe_artifacts(store, project_id)
    probe_scores = [score for row in artifacts if (score := _probe_score(row["content"])) is not None]
    ticket_dist = await efficiency.ticket_distribution(store, project_id)
    return {
        "project_id": project_id,
        "project_name": project["name"],
        "delivery": {
            "completed_requirements": len(completed_reqs),
            "avg_delivery_days": _average(valid_days),
            "recent_requirements": [
                {"id": r["id"], "title": r["title"], "status": r["status"],
                 "days": r["days"], "completed": bool(r["completed_at"])}
                for r in req_stats[:10]
            ],
        },
        "agent_time": [
            {"agent": r["agent_type"], "calls": r["calls"],
             "total_seconds": round((r["total_ms"] or 0) / 1000, 1),
             "avg_seconds": round((r["avg_ms"] or 0) / 1000, 1),
             "input_tokens": r["total_input_tokens"] or 0,
             "output_tokens": r["total_output_tokens"] or 0}
            for r in agent_time
        ],
        "rework": {
            "top_tickets": [
                {"id": r["id"], "title": r["title"], "rework_count": r["rework_count"]}
                for r in rework_rank
            ],
        },
        "smart_probe": {
            "avg_score": _average(probe_scores),
            "sample_count": len(probe_scores),
        },
        "ticket_distribution": [{"status": r["status"], "count": r["cnt"]} for r in ticket_dist],
    }
