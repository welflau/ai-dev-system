"""复用同项目已登记的试片，原件不动，状态、来源索引和真实人审卡一次提交。"""
import asyncio
import json
import tempfile
from pathlib import Path
from urllib.parse import quote

from events import event_manager
from repositories import artifacts, projects, trial_reuse as records
from repositories.ticket_state import transition
from services import trial_reuse_files as fs
from utils import generate_id
from video_clip_plan import load_ticket_plan


async def unresolved(store, pid, source):
    return [j for j in await records.source_jobs(store,pid,source) if j["status"] in ("waiting","running","tracking_lost")]


async def recovery_data(store, ticket):
    pid, tid = ticket["project_id"], ticket["id"]
    if ticket["status"] != "blocked" or ticket.get("active_run_id"):
        raise ValueError("工单不在可恢复的阻塞状态")
    repo = await projects.get_repo_path(store, pid)
    if not repo:
        raise ValueError("没有项目工作目录")
    rows = [r for r in await artifacts.for_ticket(store, tid) if r.get("produced_by") != "director-reuse"]
    brief, trial = await asyncio.to_thread(fs.candidate, repo, rows)
    source = brief["ticket_id"]
    if not await records.source_ticket(store, pid, source):
        raise ValueError("来源工单不属于本项目")
    source_rows = await artifacts.for_ticket(store, source)
    files = await asyncio.to_thread(fs.inventory, repo, brief, trial, source_rows, pid)
    pending = await unresolved(store, pid, source)
    return Path(repo).resolve(), brief, files, pending


async def describe(store, ticket):
    _, brief, files, pending = await recovery_data(store, ticket)
    clips = sorted(Path(k).name for k in files if k.startswith("video/"))
    return {"source_ticket_id": brief["ticket_id"], "clips": clips, "unresolved": pending,
            "label": f"复用 {'、'.join(clips)}，只送审、不重新生成（来源 {brief['ticket_id']}）"}


async def decision_evidence(store, pid, tid, gate, note):
    repo = await projects.get_repo_path(store, pid)
    plan = load_ticket_plan(repo, gate["work_slug"], tid, pid)
    source = gate["reuse_source"]
    def verify():
        manifest = json.loads(fs.safe_file(plan.folder, "reuse-manifest.json").read_text(encoding="utf-8"))
        if manifest["ticket_id"] != tid or manifest["source_ticket_id"] != source:
            raise ValueError("复用清单的归属已变化")
        clips = {r["file"]:r for r in manifest["files"] if r["file"].startswith("video/")}
        if "video/片段01.mp4" not in clips or any(fs.digest(fs.safe_file(plan.folder, k)) != r["sha256"] for k,r in clips.items()):
            raise ValueError("复用原片与来源记录不一致，请重新核查")
        return clips
    clips = await asyncio.to_thread(verify)
    jobs = await records.source_jobs(store,pid,source)
    if any(j["status"] in ("waiting","running") for j in jobs):
        raise ValueError("来源工单还有在途视频任务，等待结果后再继续")
    snapshot = set(gate.get("reconcile_jobs") or [])
    for j in jobs:
        if j["id"] in snapshot and j["status"] == "done" and "video/"+Path(j["result_path"] or "").name not in clips:
            raise ValueError("旧任务已完成，请先取回并登记其片段，打回此卡后重新导入，不要重复生成")
    lost = [j["id"] for j in jobs if j["status"] == "tracking_lost"]
    if lost and (not set(lost).issubset(snapshot) or not note.strip()):
        raise ValueError("旧任务结果尚未核实，不会再次提交；请先核查供应商记录")
    return {"work_slug":gate["work_slug"], "source_ticket_id":source, "cleared_jobs":lost, "supplier_review":note}


async def reuse_before_generation(store, plan, pid, tid, filename):
    """在生成工具边界核对已复用的文件和真实审片决定；CLI 和 API 两条路径同用。"""
    brief = json.loads((plan.folder/"video_brief.json").read_text(encoding="utf-8-sig"))
    if not brief.get("recovered_from"):
        return None
    source = brief["recovered_from"]["ticket_id"]
    manifest = json.loads(fs.safe_file(plan.folder, "reuse-manifest.json").read_text(encoding="utf-8"))
    if manifest.get("ticket_id") != tid or manifest.get("source_ticket_id") != source:
        raise ValueError("恢复清单不属于本工单")
    rel = "video/"+filename
    for r in manifest["files"]:
        if r["file"] == rel:
            path = fs.safe_file(plan.folder, rel)
            if await asyncio.to_thread(fs.digest, path) != r["sha256"]:
                raise ValueError("原片已变化，停止重复生成")
            return {"reused":True, "source_ticket_id":source, "path":f"works/{plan.folder.name}/{rel}"}
    row = await records.approval(store,pid,tid)
    evidence = json.loads((row or {}).get("detail") or "{}")
    if evidence.get("work_slug") != plan.folder.name or evidence.get("source_ticket_id") != source:
        raise ValueError("复用试片尚未确认，不能派发缺片")
    for j in await records.source_jobs(store,pid,source):
        if j["status"] in ("waiting","running") or (j["status"] == "tracking_lost" and j["id"] not in evidence.get("cleared_jobs", [])):
            raise ValueError("来源任务尚未核查，不重复生成")
        if j["status"] == "done" and (Path(j["result_path"] or "").name == filename or
                                     (not j["result_path"] and j["id"] in evidence.get("cleared_jobs", []))):
            raise ValueError("来源任务已有结果，请先取回原片，不再提交")
    if (plan.folder / rel).exists():
        raise ValueError(f"{filename} 已存在，请核对后复用，不覆盖")
    return None


async def recover(store, ticket, expected_source):
    repo, brief, files, pending = await recovery_data(store, ticket)
    pid, tid, source = ticket["project_id"], ticket["id"], brief["ticket_id"]
    if expected_source != source:
        raise ValueError("来源工单已变化，请重新查看恢复选项")
    mid = generate_id("MSG")
    slug = "reuse-" + mid
    work = repo / "works" / slug
    session = await records.session(store, pid, ticket.get("source_session_id"))
    sid = (session or {}).get("id") or f"default_{pid}"
    with tempfile.TemporaryDirectory(dir=repo, prefix=".ads-trial-") as temp:
        stage = Path(temp) / slug
        manifest = await asyncio.to_thread(fs.prepare, stage, files, brief, ticket, slug)
        prefix = "works/"+slug+"/"
        clips = sorted(prefix+r["file"] for r in manifest if r["file"].startswith("video/"))
        summary = f"已从 {source} 复用 {len(clips)}/{brief['total_clips']} 段画面。请核对片段 01 的画面、旁白和音色。"
        if pending:
            summary += " 来源工单仍有视频任务待核查：" + "、".join(j["id"] for j in pending) + "。核查前不会派发补片。"
        gate = {"type":"confirm_video_gate", "gate":"clip", "title":"复核已有试片", "summary":summary,
                "ticket_id":tid, "project_id":pid, "session_id":sid, "_message_id":mid, "waiting_human":True,
                "work_slug":slug, "mode":brief.get("mode"), "preview_paths":[clips[0]],
                "preview_urls":[{"path":clips[0],"url":f"/api/projects/{quote(pid)}/git/file-raw?path={quote(clips[0])}"}],
                "reuse_source":source, "reconcile_jobs":[j["id"] for j in pending]}
        result = {"status":"waiting_human", "skill_status":"waiting_human", "skill_id":"director-clip-trial",
                  "outputs":clips, "waiting_human":gate}
        detail = {"message":summary, "source_ticket_id":source, "outputs":clips,
                  "manifest":prefix+"reuse-manifest.json", "gate_message_id":mid}
        published = False

        async def save(conn, timestamp):
            nonlocal published
            if work.exists():
                raise ValueError("目标作品包已存在，未覆盖")
            stage.rename(work)
            published = True
            await records.save_review(conn, timestamp, ticket, result, manifest)
        try:
            ok = await transition(store, project_id=pid, ticket_id=tid, expected="blocked", target="director_clip_trial_ready",
                                  expected_run=None, agent="Operator", action="reuse_trial", detail=detail,
                                  write_related=save, publish_log=True)
        except Exception:
            if published:
                work.rename(stage)
            raise
        if not ok:
            raise ValueError("工单状态已变化，请刷新")
    await event_manager.publish_to_project(pid, "chat_mcp_action", {"action":gate,"msg_id":mid,"session_id":sid})
    return {"message":"已有试片已送审，未发起生成", "new_status":"director_clip_trial_ready","gate":gate}
