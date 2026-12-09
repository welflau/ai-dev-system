"""补完制片的来源读取与恢复事务写入。来源可在回收站；从不修改来源。"""
import json
import mimetypes
from pathlib import Path
from utils import generate_id


async def source_ticket(store, pid, tid):
    return await store.fetch_one("SELECT id FROM tickets WHERE project_id=? AND id=?", (pid, tid))


async def source_jobs(store, pid, tid):
    return await store.fetch_all("SELECT id,status,result_path FROM ai_gen_tasks WHERE project_id=? AND ticket_id=? "
                                 "AND kind='video' ORDER BY id", (pid, tid))


async def approval(store, pid, tid):
    return await store.fetch_one("SELECT detail FROM ticket_logs WHERE project_id=? AND ticket_id=? AND action='video_gate_confirm' "
                                 "AND from_status='director_clip_trial_ready' ORDER BY created_at DESC LIMIT 1", (pid,tid))


async def session(store, pid, preferred):
    return await store.fetch_one("SELECT id FROM chat_sessions WHERE project_id=? ORDER BY CASE WHEN id=? THEN 0 ELSE 1 END, "
                                 "updated_at DESC LIMIT 1", (pid, preferred or ""))


async def save_review(conn, timestamp, ticket, result, manifest):
    gate = result["waiting_human"]
    pid, tid, slug = ticket["project_id"], ticket["id"], gate["work_slug"]
    await conn.execute("UPDATE tickets SET result=?,diagnosis=NULL,active_run_id=NULL WHERE id=?",
                       (json.dumps(result, ensure_ascii=False), tid))
    await conn.execute("INSERT INTO chat_messages(id,project_id,session_id,role,content,action_type,action_data,action_state,created_at) "
                       "VALUES(?,?,?,'assistant',?,'confirm_video_gate',?,'pending',?)",
                       (gate["_message_id"], pid, gate["session_id"], gate["title"], json.dumps(gate, ensure_ascii=False), timestamp))
    for r in manifest:
        kinds = [r["kind"]] if r["kind"] else []
        if r["file"] == "video/片段01.mp4":
            kinds = ["video_clip","clip_trial"]
        for kind in kinds:
            path = f"works/{slug}/"+r["file"]
            meta = {**r, "source_ticket_id":gate["reuse_source"], "rel_path_in_skill_output":slug+"/"+r["file"]}
            await conn.execute("INSERT INTO artifacts(id,project_id,requirement_id,ticket_id,type,kind,name,path,"
                               "size_bytes,mime,produced_by,metadata,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                               (generate_id("ART"), pid, ticket.get("requirement_id"), tid, kind, kind, Path(path).name,
                                path, r["size"], mimetypes.guess_type(path)[0], "director-reuse", json.dumps(meta,ensure_ascii=False), timestamp))
