import asyncio
import json
import shutil
import sqlite3
import subprocess
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from database import Database
from events import event_manager
from repositories import tickets
from services import trial_reuse as reuse, video_gate_decision
from services.ticket_gate import load_ticket_pending_gate
from video_clip_plan import load_ticket_plan


@pytest_asyncio.fixture
async def sample(tmp_path, monkeypatch):
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        date = dict(created_at="2026-01-01", updated_at="2026-01-01")
        await db.insert("projects", dict(id="P",name="P",git_repo_path=str(tmp_path),**date))
        await db.insert("requirements", dict(id="R",project_id="P",title="R",description="",**date))
        for t,status in [("old","trashed"),("new","blocked")]:
            await db.insert("tickets",dict(id=t,title=t,requirement_id="R",project_id="P",status=status,**date))
        pkg = tmp_path/"works"/"original"
        (pkg/"video").mkdir(parents=True)
        brief = pkg/"video_brief.json"
        brief.write_text(json.dumps(dict(ticket_id="old",slug="original",total_clips=3)))
        if not shutil.which("ffmpeg"):
            pytest.skip("requires ffmpeg to check actual trial frames")
        clip = pkg/"video"/"片段01.mp4"
        subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","color=c=red:s=16x16","-t","0.1","-c:v","mpeg4",str(clip)],check=True)
        for t in ("old","new"):
            for path,kind in [(brief,"video_brief"),(clip,"clip_trial")]:
                rel = path.relative_to(tmp_path).as_posix()
                await db.insert("artifacts",dict(id=t+kind,ticket_id=t,project_id="P",requirement_id="R",
                                path=rel,kind=kind,type=kind,created_at="2026",size_bytes=path.stat().st_size,
                                metadata=json.dumps(dict(rel_path_in_skill_output=rel.removeprefix("works/")))))
        await db.insert("ai_gen_tasks",dict(id="job",kind="video",provider="test",project_id="P",ticket_id="old",
                                           status="tracking_lost",**date))
        monkeypatch.setattr(event_manager, "publish_to_project", AsyncMock())
        yield db, tmp_path, await tickets.get_by_id(db, "new")
    finally:
        await db.disconnect()


@pytest.mark.asyncio
async def test_import_once_real_gate_and_no_duplicate_generation(sample,monkeypatch):
    db, repo, ticket = sample
    outcomes = await asyncio.gather(*(reuse.recover(db,ticket,"old") for _ in range(2)), return_exceptions=True)
    assert sum(isinstance(x,ValueError) for x in outcomes) == 1
    assert len(list((repo/"works").glob("reuse-*"))) == 1
    assert json.loads((repo/"works/original/video_brief.json").read_text())["ticket_id"] == "old"
    ready = await tickets.get_by_id(db,"new")
    assert ready["status"] == "director_clip_trial_ready"
    gate = await load_ticket_pending_gate(db,"P","new",ready)
    assert gate["_message_id"] and gate["reconcile_jobs"] == ["job"]
    plan = load_ticket_plan(str(repo),None,"new","P")
    assert (await reuse.reuse_before_generation(db,plan,"P","new","片段01.mp4"))["reused"]
    with pytest.raises(ValueError,match="未确认"):
        await reuse.reuse_before_generation(db,plan,"P","new","片段02.mp4")
    with pytest.raises(ValueError,match="核实"):
        await video_gate_decision.resolve(db,ready,"confirm","",gate["_message_id"])
    assert (await tickets.get_by_id(db,"new"))["status"] == "director_clip_trial_ready"
    fake = AsyncMock()
    monkeypatch.setattr(video_gate_decision,"get_orchestrator",lambda:fake)
    done = await video_gate_decision.resolve(db,ready,"confirm","",gate["_message_id"],"供应商记录显示未受理")
    assert done["to"] == "director_clip_trial_done"
    await asyncio.sleep(0)
    fake.process_ticket.assert_awaited_once()
    assert await reuse.reuse_before_generation(db,plan,"P","new","片段02.mp4") is None
    assert len(await db.fetch_all("SELECT id FROM ai_gen_tasks")) == 1


@pytest.mark.asyncio
async def test_failure_rolls_back_package_gate_and_status(sample):
    db,repo,ticket = sample
    await db.execute("CREATE TRIGGER fail BEFORE INSERT ON ticket_logs BEGIN SELECT RAISE(ABORT,'test interruption'); END")
    with pytest.raises(sqlite3.IntegrityError):
        await reuse.recover(db,ticket,"old")
    assert (await tickets.get_by_id(db,"new"))["status"] == "blocked"
    assert not list((repo/"works").glob("reuse-*"))
    assert not await db.fetch_all("SELECT id FROM chat_messages WHERE action_type='confirm_video_gate'")
    assert not await db.fetch_all("SELECT id FROM artifacts WHERE produced_by='director-reuse'")
