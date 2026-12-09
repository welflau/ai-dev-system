"""A pause belongs to a ticket's dispatch, never to the entire project or the provider globally."""
import asyncio
import json
import re
from functools import partial
from pathlib import Path

from fastapi import HTTPException
from repositories import tickets
from repositories import ticket_state
from services import lightai_connection


REASONS = {
    "auth": "Light AI 凭据无效、已过期或没有权限",
    "missing": "尚未配置 Light AI 凭据",
    "busy": "Light AI 暂未接受任务（请求受限）",
    "offline": "无法连接 Light AI 服务",
    "unknown": "Light AI 连接中断，需先核实云端任务结果",
}


def _json(value):
    try:
        d = json.loads(value or "{}")
        return d if isinstance(d, dict) else {}
    except (TypeError, ValueError):
        return {}


def creation_reason(error):
    # Only creation errors produced by our adapter; never classify prompt moderation
    # or a general error message merely because it mentions an API key.
    prefix = "LightAI 创建视频任务失败: "
    if not isinstance(error, str) or not error.startswith(prefix):
        return None
    m = re.match(r"HTTP (\d{3})\b", error[len(prefix):])
    if m:
        code = int(m[1])
        return ("auth" if code in (401, 403) else "busy" if code == 429 else
                "unknown" if code >= 500 or code == 408 else None)
    return "offline" if any(s in error for s in ("getaddrinfo", "Connection refused", "10061", "11001")) else "unknown"


async def dispatch_stopped(context):
    rid = context.get("dispatch_run_id")
    if not rid:
        return False
    from database import db
    row = await db.fetch_one("SELECT active_run_id FROM tickets WHERE project_id=? AND id=?",
                             (context.get("project_id"),context.get("ticket_id")))
    return not row or row["active_run_id"] != rid


async def run_until_paused(store, pid, tid, rid, execute, announce):
    """The CLI's MCP subprocess cannot publish on the web server's in-memory event bus."""
    worker = asyncio.create_task(execute)
    try:
        while True:
            done,_ = await asyncio.wait({worker}, timeout=2)
            if done:
                return worker.result()
            row = await store.fetch_one("SELECT active_run_id,status FROM tickets WHERE id=? AND project_id=?",(tid,pid))
            if row and row["active_run_id"] == rid:
                continue
            stopped = await store.fetch_one("""SELECT id FROM ticket_logs WHERE project_id=? AND ticket_id=?
                AND action='blocked' AND json_valid(detail) AND json_extract(detail,'$.provider_pause')='lightai'
                AND json_extract(detail,'$.dispatch_run_id')=? LIMIT 1""",(pid,tid,rid))
            if stopped:
                if row and row["status"]=="blocked":
                    await announce(pid,"ticket_status_changed",{"ticket_id":tid,"to":"blocked","provider_pause":"lightai"})
                return {"status":"error","message":"Light AI 工作流已暂停","pause_announced":True}
    finally:
        if not worker.done():
            worker.cancel()
            await asyncio.gather(worker,return_exceptions=True)


async def saved_output(context, path, kind):
    """None: ordinary execution. On a resumed stage, only reuse a recorded local output."""
    rid = context.get("dispatch_run_id")
    if not rid or not path.exists():
        return None
    from database import db
    tid, pid = context.get("ticket_id"),context.get("project_id")
    before = await db.fetch_one("""SELECT action,detail FROM ticket_logs WHERE project_id=? AND ticket_id=?
        AND from_status IS NOT to_status AND to_status IS NOT NULL AND rowid < (
          SELECT rowid FROM ticket_logs WHERE project_id=? AND ticket_id=? AND action='assign'
          AND json_valid(detail) AND json_extract(detail,'$.dispatch_run_id')=? ORDER BY rowid DESC LIMIT 1)
        ORDER BY rowid DESC LIMIT 1""",(pid,tid,pid,tid,rid))
    if not before or before["action"]!="unblock" or not _json(before["detail"]).get("resumed_pause_id"):
        return None
    if not path.is_file() or not path.stat().st_size or path.resolve()!=path or not path.is_relative_to(Path(context["repo_path"]).resolve()):
        return False
    row = await db.fetch_one("""SELECT id FROM ai_gen_tasks WHERE project_id=? AND ticket_id=? AND kind=?
        AND status='done' AND result_path=? LIMIT 1""",(pid,tid,kind,str(path)))
    return bool(row)


async def stop(context, reason, *, job_id=None):
    """Can be called by the skill MCP process; an old subprocess cannot stop a new attempt."""
    rid, pid, tid = (context.get(k) for k in ("dispatch_run_id", "project_id", "ticket_id"))
    if not all((rid, pid, tid)) or reason not in REASONS:
        return False
    from database import db
    row = await db.fetch_one("""SELECT from_status,to_status FROM ticket_logs
        WHERE project_id=? AND ticket_id=? AND action='assign' AND json_valid(detail)
        AND json_extract(detail,'$.dispatch_run_id')=? ORDER BY rowid DESC LIMIT 1""",(pid,tid,rid))
    if not row:
        return False
    return await ticket_state.transition(db, project_id=pid, ticket_id=tid, expected=row["to_status"],
        expected_run=rid, target="blocked", agent="System", action="blocked", level="warning", publish_log=True,
        event_payload={"ticket_id":tid,"from":row["to_status"],"to":"blocked","provider_pause":"lightai"},
        detail={"provider_pause":"lightai", "reason":reason, "job_id":job_id, "resume_target":row["from_status"],
                "message":REASONS[reason]+"；工作流已暂停，等待手动继续。"})


async def current(store, pid, ticket):
    if ticket.get("status") != "blocked":
        return None
    tid = ticket["id"]
    last = await store.fetch_one("""SELECT id,action,created_at,from_status,to_status,detail FROM ticket_logs
        WHERE project_id=? AND ticket_id=? AND from_status IS NOT to_status AND to_status IS NOT NULL
        ORDER BY created_at DESC,rowid DESC LIMIT 1""",(pid,tid))
    if not last or last["action"] != "blocked" or last["to_status"] != "blocked":
        return None
    d = _json(last["detail"])
    reason, target, job_id = d.get("reason"), d.get("resume_target"), d.get("job_id")
    if d.get("provider_pause") != "lightai" or reason not in REASONS:
        # Historical Director records lost the provider error in “missing clips”.
        # Require this attempt's adjacent assignment + matching failed submission, not an old ticket error.
        if last["from_status"] not in ("director_batch_gen_in_progress", "director_clip_trial_in_progress"):
            return None
        a = await store.fetch_one("""SELECT id,action,agent_type,created_at,from_status,to_status FROM ticket_logs
            WHERE project_id=? AND ticket_id=? AND created_at<? AND to_status IS NOT NULL AND from_status IS NOT to_status
            ORDER BY created_at DESC,rowid DESC LIMIT 1""",(pid,tid,last["created_at"]))
        if not a or a["action"]!="assign" or a["agent_type"]!="SkillAgent" or a["to_status"]!=last["from_status"]:
            return None
        j = await store.fetch_one("""SELECT id,provider,status,error,external_task_id FROM ai_gen_tasks
            WHERE project_id=? AND ticket_id=? AND kind='video' AND source='director'
            AND created_at>=? AND created_at<=? ORDER BY created_at DESC,rowid DESC LIMIT 1""",
            (pid,tid,a["created_at"],last["created_at"]))
        if not j or j["status"]!="failed" or j["provider"]!="lightai" or j["external_task_id"]:
            return None
        reason, target, job_id = creation_reason(j["error"]), a["from_status"], j["id"]
        if not reason:
            return None
    return {"provider":"lightai", "pause_id":last["id"], "reason":reason, "message":REASONS[reason],
            "stage":last["from_status"], "target":target, "can_resume":bool(target),
            "requires_reconciliation":reason=="unknown", "job_id":job_id}


async def resume(store, pid, ticket, pause_id, stages, *, reconciliation="", probe=None, notify=None):
    pause = await current(store,pid,ticket)
    if not pause or pause["pause_id"] != pause_id:
        raise HTTPException(409, "暂停记录已变化，请重新打开工单")
    note = reconciliation.strip() if pause["requires_reconciliation"] else ""
    if pause["requires_reconciliation"] and not (8 <= len(note) <= 500):
        raise HTTPException(409, "请先核实原任务未受理或已失败，并填写供应商核查依据后再继续")
    target = pause["target"]
    if not any(s.get("trigger_on")==target and s.get("id", "")+"_in_progress"==pause["stage"] for s in stages):
        raise HTTPException(409, "原阶段已不在当前 SOP，请核对工作流")
    health = await (probe or lightai_connection.check)()
    if health["status"]!="ok":
        raise HTTPException(409, health["message"]+"；工单保持暂停")
    tid = ticket["id"]
    # Re-read the exact pause inside the write transaction after the network call (double click / ABA).
    async with store.transaction() as conn:
        async with conn.execute("""SELECT id FROM ticket_logs WHERE project_id=? AND ticket_id=?
            AND from_status IS NOT to_status AND to_status IS NOT NULL ORDER BY created_at DESC,rowid DESC LIMIT 1""",
            (pid,tid)) as cursor:
            last = await cursor.fetchone()
        if not last or last[0]!=pause_id:
            raise HTTPException(409, "该暂停已处理，请刷新工单")
        if pause["requires_reconciliation"] and pause["job_id"]:
            async with conn.execute("SELECT status FROM ai_gen_tasks WHERE project_id=? AND ticket_id=? AND id=?",
                                    (pid,tid,pause["job_id"])) as cur:
                job = await cur.fetchone()
            if not job or job[0] not in ("tracking_lost","failed"):
                raise HTTPException(409,"原任务仍在执行或已有结果，请核对原片，不重新提交")
        log = await ticket_state.record_in_transaction(conn,project_id=pid,ticket_id=tid,expected="blocked",
            target=target,expected_run=None,agent="Operator",action="unblock",
            detail={"message":"Light AI 连接已验证，手动继续原阶段", "resumed_pause_id":pause_id,
                    **({"reviewed_job":pause["job_id"],"supplier_review":note} if note else {})},
            write_related=partial(tickets.clear_action,ticket_id=tid))
        if not log:
            raise HTTPException(409, "工单已不在本次暂停状态")
    await ticket_state.publish_log(pid,log)
    await ticket_state._publish(pid,"ticket_status_changed",{"ticket_id":tid,"from":"blocked","to":target})
    if notify:
        await notify(pid,tid)
    return {"new_status":target,"message":"已手动恢复，原阶段等待派单"}
