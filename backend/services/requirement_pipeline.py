"""根据项目的 SOP 阶段构建需求流水线。时间按实际瞬间比较，响应保留原时间字符串。"""
import json
import logging

from pipeline_view import build_pipeline_stages
from repositories import projects, requirements
from repositories import requirement_pipeline as records
from runtime_facade import get_orchestrator
from sop import loader
from time_utils import parse_time, utc_now

logger = logging.getLogger(__name__)
_AGENTS = {"architecture": "ArchitectAgent", "development": "DevAgent", "testing": "TestAgent"}
_SUB_STATUS = {"done": "completed", "running": "in_progress", "failed": "in_progress", "pending": "pending"}


def _instant(raw):
    try:
        return parse_time(raw).timestamp()
    except (TypeError, ValueError, AttributeError, OSError, OverflowError):
        return None


def _edge(values, select):
    instants = [(instant, raw) for raw in values if (instant := _instant(raw)) is not None]
    return select(instants, key=lambda pair: pair[0])[1] if instants else None


def _duration(start, end, now):
    start = _instant(start)
    end = _instant(end) if end else now
    return max(0, int(end - start)) if start is not None and end is not None else None


def ticket_stage_status(status, stage, past, pre):
    if status in past:
        return "done"
    if status in stage:
        if "rejected" in status or "failed" in status:
            return "failed"
        if "done" in status or "passed" in status:
            return "done"
        return "running"
    return "pending"


def _warning(result):
    try:
        data = json.loads(result) if isinstance(result, str) else result
        summary = data["test_result"]["summary"]
        return bool(summary.get("pass_rate", 100) < 100 or summary.get("issues")) if isinstance(summary, dict) else False
    except (KeyError, TypeError, ValueError, RecursionError):
        return False


def _stage(key, name, icon, status, jobs):
    return {"key": key, "name": name, "icon": icon, "status": status, "jobs": jobs,
            "has_warning": any(j.get("has_warning") for j in jobs), "has_error": any(j.get("has_error") for j in jobs)}


def _job(key, agent, status, subtasks, *, start=None, end=None, duration=None, count=0):
    return {"id": key, "title": agent, "status": status, "agent": agent, "duration": duration,
            "started_at": start, "completed_at": end, "subtasks": subtasks, "log_count": count}


def _analysis(req, times, now):
    status = {"analyzing": "running", "decomposed": "done", "in_progress": "done", "completed": "done",
              "cancelled": "cancelled"}.get(req["status"], "pending")
    jobs = []
    if req["status"] != "submitted":
        job_status = status if status in ("running", "done") else "pending"
        start = _edge(times, min) or req["created_at"]
        end = _edge(times, max) if job_status == "done" else None
        span = _duration(start, end, now)
        tasks = [{"title": "PRD 需求分析", "status": _SUB_STATUS[job_status], "duration": span}]
        if req.get("prd_content"):
            tasks.append({"title": "需求拆单", "status": "completed", "duration": None})
        jobs.append(_job(f"job-analysis-{req['id'][-6:]}", "ProductAgent", job_status, tasks,
                         start=start, end=end, duration=span, count=len(times)))
    return _stage("requirement_analysis", "需求分析", "📋", status, jobs)


def _merge(req, definition, active):
    status = "pending"
    if req["status"] == "completed":
        status = "done"
    elif active and all(t["status"] in ("testing_done", "deployed") for t in active):
        status = "running"
    jobs = []
    tail = req["id"][-6:]
    if status in ("done", "running"):
        branch = req.get("branch_name")
        tasks = [{"title": f"合并 {branch} → develop" if branch else "合并到 develop",
                  "status": _SUB_STATUS[status], "duration": None}]
        end = req.get("completed_at")
        jobs.append(_job(f"job-merge-{tail}", "Orchestrator", status, tasks, start=end, end=end if status == "done" else None))
    elif req["status"] != "submitted":
        jobs.append(_job(f"expected-merge-{tail}", "Orchestrator", "pending",
                         [{"title": "等待所有工单测试通过后合入 develop", "status": "pending", "duration": None}]))
    return _stage(definition["key"], definition["name"], definition.get("icon", ""), status, jobs)


def _work_job(req, key, agent, active, stage, past, pre, now):
    classified = [(t, ticket_stage_status(t["status"], stage, past, pre)) for t in active]
    statuses = {state for _, state in classified}
    status = "done" if statuses == {"done"} else next((s for s in ("failed", "running") if s in statuses), "pending")
    started = [t for t, state in classified if state != "pending"]
    start = _edge((t["started_at"] for t in started), min)
    end = _edge((t["completed_at"] for t in started), max)
    subtasks = []
    for t, state in classified:
        error = t["status"] in ("testing_failed", "acceptance_rejected")
        subtasks.append({"title": t["title"], "status": _SUB_STATUS[state], "ticket_id": t["id"], "has_error": error,
                         "has_warning": not error and _warning(t["result"]),
                         "duration": _duration(t["started_at"], t["completed_at"], now) if state != "pending" else None})
    job = _job(f"job-{key}-{req['id'][-6:]}", agent, status, subtasks, start=start if status != "pending" else None,
               end=end if status == "done" else None, duration=_duration(start, end, now),
               count=sum(t["log_count"] for t in started))
    only = active[0] if len(active) == 1 else {}
    return {**job, "ticket_id": only.get("id"), "ticket_title": only.get("title", f"{len(active)} 个工单"),
            "ticket_status": only.get("status"), "has_warning": any(s["has_warning"] for s in subtasks),
            "has_error": any(s["has_error"] for s in subtasks)}


def _work(req, definition, tickets, active, past, pre, now):
    key, name = definition["key"], definition["name"]
    stage = set(definition.get("in_statuses", []))
    states = {t["status"] for t in tickets}
    if active and all(t["status"] in past for t in active):
        status = "done"
    elif states & stage:
        status = "running"
    else:
        status = "pending" if not tickets or states & pre else "done"
    jobs = []
    agent = _AGENTS.get(key, name)
    if active:
        jobs.append(_work_job(req, key, agent, active, stage, past, pre, now))
    elif req["status"] != "submitted":
        job = _job(f"expected-{key}", agent, "pending", [{"title": name, "status": "pending", "duration": None}])
        jobs.append({**job, "ticket_id": None, "ticket_title": name, "ticket_status": "pending"})
    return _stage(key, name, definition.get("icon", ""), status, jobs)


async def report(store, project_id, req_id):
    req = await requirements.get_for_project(store, project_id=project_id, requirement_id=req_id)
    if req is None:
        return None
    from git_policy import policy_for
    raw = await projects.get_project(store, project_id)
    traits = [str(t) for t in projects.trait_array((raw or {}).get("traits"))]
    try:
        config = loader.compose_sop(traits=traits, ticket_type=None)
    except Exception:
        logger.warning("组合项目 %s 的 SOP 失败，使用全局配置", project_id, exc_info=True)
        config = getattr(get_orchestrator(), "_sop_config", None) or {}
    pipeline = build_pipeline_stages(config)
    tickets = await records.tickets(store, project_id, req_id)
    active = [t for t in tickets if t["status"] != "cancelled"]
    times = await records.analysis_times(store, project_id, req_id) if req["status"] != "submitted" else []
    now = utc_now().timestamp()
    stages = [_analysis(req, times, now)]
    for definition in pipeline["defs"][1:]:
        key = definition["key"]
        if key == "merge_develop" and not policy_for(raw).managed:
            continue
        stages.append(_merge(req, definition, active) if key == "merge_develop" else
                      _work(req, definition, tickets, active, pipeline["past"].get(key, set()), pipeline["pre"].get(key, set()), now))
    status = {"completed": "success", "cancelled": "cancelled", "paused": "paused", "submitted": "pending"}.get(req["status"], "running")
    return {"requirement": req, "exec_status": status, "trigger_time": req["created_at"],
            "start_time": req.get("updated_at") if req["status"] != "submitted" else None, "end_time": req.get("completed_at"),
            "total_duration": _duration(req["created_at"], req.get("completed_at"), now), "stages": stages,
            "total_tickets": len(tickets), "logs": await records.recent_logs(store, project_id, req_id)}
