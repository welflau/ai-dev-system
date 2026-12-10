"""画布的项目边界、历史隔离、证明材料和只读接口。"""
import pytest
import pytest_asyncio
from fastapi import HTTPException

from api import projects
from database import Database


@pytest_asyncio.fixture
async def store(monkeypatch):
    d = Database(":memory:")
    await d.connect()
    try:
        await d.init_tables()
        monkeypatch.setattr(projects, "db", d)
        stamp = dict(created_at="now", updated_at="now")
        for pid, state in (("p", "trashed"), ("q", "deployed")):
            await d.insert("projects", dict(id=pid, name=pid, **stamp))
            await d.insert("requirements", dict(id=pid, project_id=pid, title=pid, description="", **stamp))
            await d.insert("tickets", dict(id=pid, project_id=pid, requirement_id=pid, title=pid, status=state, **stamp))
            await d.insert("artifacts", dict(id=pid, project_id=pid, ticket_id=pid, type="text", name=pid,
                                             content="content-"+pid, created_at="now"))
        yield d
    finally:
        await d.disconnect()


@pytest.mark.asyncio
@pytest.mark.real_plugin_skills
@pytest.mark.real_builtin_skills
async def test_canvas_shows_effective_director_sop_before_any_execution(store):
    await store.execute("UPDATE projects SET traits=? WHERE id=?", ('["category:video","pipeline:video"]', "q"))
    for tid, kind in (("video", "feature"), ("redo", "polish")):
        await store.insert("tickets", dict(id=tid, project_id="q", requirement_id="q", title=tid,
                                          status="pending", type=kind, created_at="now", updated_at="now"))

    video = await projects.get_project_canvas("q", ticket_id="video")
    assert video["events"] == []
    stages = [s for s in video["sop"]["stages"] if s["id"].startswith("director_")]
    assert [s["id"] for s in stages] == [
        "director_brief", "director_script", "director_visual", "director_prompts",
        "director_clip_trial", "director_batch_gen", "director_deliver",
    ]
    assert {s["status"] for s in stages} == {"pending"}
    assert {s["id"] for s in stages if s["human_gate"]} == {
        "director_brief", "director_script", "director_visual", "director_clip_trial",
    }
    assert {"from": "director_brief", "to": "director_script", "kind": "artifact",
            "artifact": "video_brief", "required": True} in video["sop"]["edges"]

    await store.execute("UPDATE tickets SET status=? WHERE id=?", ("director_brief_ready", "video"))
    review = await projects.get_project_canvas("q", ticket_id="video")
    assert [s["id"] for s in review["sop"]["stages"] if s["status"] == "review"] == ["director_brief"]

    redo = await projects.get_project_canvas("q", ticket_id="redo")
    assert [s["id"] for s in redo["sop"]["stages"] if s["id"].startswith("director_")] == ["director_polish"]


@pytest.mark.asyncio
async def test_read_scope_and_content_do_not_cross_project_or_restore_history(store):
    assert (await projects.get_project_canvas("p"))["tickets"] == []
    view = await projects.get_project_canvas("p", include_history=True)
    assert [(t["id"],t["artifact_count"]) for t in view["tickets"]] == [("p",1)]
    assert [a["id"] for a in view["tickets"][0]["preview_items"]] == ["p"]
    assert all("content" not in a for a in view["tickets"][0]["preview_items"])
    for args in (("p","p",False),("q","p",True),("missing",None,False)):
        with pytest.raises(HTTPException) as err:
            await projects.get_project_canvas(*args)
        assert err.value.status_code == 404
    for args in (("p","p","p",False),("q","p","p",True),("p","p","q",True)):
        with pytest.raises(HTTPException) as err:
            await projects.get_canvas_artifact(*args)
        assert err.value.status_code == 404
    assert (await projects.get_canvas_artifact("p","p","p",True))["content"] == "content-p"
    assert (await store.fetch_one("SELECT status FROM tickets WHERE id='p'"))["status"] == "trashed"


@pytest.mark.asyncio
async def test_job_result_preview_is_project_relative(store, tmp_path, monkeypatch):
    from services import project_canvas as canvas
    from unittest.mock import AsyncMock
    root=tmp_path/"project"
    await store.execute("UPDATE projects SET git_repo_path=? WHERE id='q'",(str(root),))
    monkeypatch.setattr(canvas.repo,"jobs",AsyncMock(return_value=[
        {"id":"inside","result_path":str(root/"video"/"shot.mp4")},
        {"id":"outside","result_path":str(tmp_path/"other"/"shot.mp4")},
        {"id":"unknown","result_path":""}]))
    monkeypatch.setattr(canvas.ticket_timeline,"view",AsyncMock(return_value={"timeline":[]}))
    assert (await canvas.detail(store,"q","q",False))["jobs"]==[
        {"id":"inside","result_path":"video/shot.mp4"},{"id":"outside"},{"id":"unknown"}]


@pytest.mark.asyncio
async def test_input_document_is_visible_without_tickets_and_preview_is_project_scoped(store, tmp_path):
    for pid in ("p","q"):
        folder=tmp_path/pid/"docs"/"Design"
        folder.mkdir(parents=True)
        (folder/"原稿.md").write_text("正文-"+pid,encoding="utf-8")
        await store.execute("UPDATE projects SET git_repo_path=? WHERE id=?", (str(tmp_path/pid),pid))
    await store.execute("UPDATE requirements SET description=? WHERE id='p'", ("按 docs/Design/原稿.md 改编。",))
    await store.execute("UPDATE requirements SET description=? WHERE id='q'", ("不是 docs/Design/原稿.md.backup",))
    view=await projects.get_project_canvas("p")
    assert not view["tickets"]
    assert view["attachments"]==[{"name":"原稿.md","path":"docs/Design/原稿.md","text_preview":True,"requirements":["p"]}]
    assert "description" not in view["requirements"][0] and "git_repo_path" not in view["project"]
    assert (await projects.get_project_canvas("q"))["attachments"][0]["requirements"]==[]
    for pid in ("p","q"):
        assert (await projects.get_canvas_attachment(pid,"原稿.md"))["content"]=="正文-"+pid
    for name in ("../原稿.md",".hidden","missing.md"):
        with pytest.raises(HTTPException) as e:
            await projects.get_canvas_attachment("p",name)
        assert e.value.status_code==404


def test_retries_remain_distinct_and_only_project_preview_links_survive():
    from services.project_canvas import _timeline_records
    rows=[{"id":str(i),"ticket_id":"a","project_id":"p","action":action,"_media_paths":["shots/a.png","../other"],
           "_preview_url":url} for i,(action,url) in enumerate([
               ("openspec_verify_failed","/api/projects/q/preview/dev/index.html"),
               ("openspec_verify","/api/projects/p/preview/dev/index.html")])]
    events,files,previews = _timeline_records(rows, "p", "a")
    assert [r["id"] for r in events] == ["0","1"]
    assert files == [{"path":"shots/a.png","source":"0"}]
    assert previews == [{"path":"/api/projects/p/preview/dev/index.html","source":"1"}]
    for url in ("https://example.org/api/projects/p/preview/dev/index.html",
                "/api/projects/p/preview/dev/%2e%2e/outside","/api/projects/p/preview/dev/../x"):
        assert not _timeline_records([{**rows[-1],"_preview_url":url}],"p","a")[2]

def test_blocked_stage_keeps_its_real_partial_output_not_a_different_skills_file():
    from services.project_canvas import _output_aliases, _timeline_records
    assets=[{"path":"artifacts/"+skill+"/clip.mp4","metadata":'{"skill_id":"'+skill+'","rel_path_in_skill_output":"video/clip.mp4"}'}
            for skill in ("trial","final")]
    aliases=_output_aliases(assets)
    rows=[{"id":"stop","ticket_id":"t","action":"blocked","_stage":"trial","_detail":{
        "skill_id":"trial","outputs":["video/clip.mp4","not_a_file","../elsewhere.mp4"]}}]
    events,files,_=_timeline_records(rows,"p","t",aliases)
    assert events[0]["files"]==["artifacts/trial/clip.mp4"]
    assert files==[{"path":"artifacts/trial/clip.mp4","source":"stop"}]
    assert all("metadata" not in a for a in assets)


@pytest.mark.asyncio
async def test_readonly_drawer_does_not_schedule_finalization(store,monkeypatch):
    from unittest.mock import AsyncMock
    from orchestrator import orchestrator
    from services import ticket_detail
    finalize=AsyncMock()
    monkeypatch.setattr(orchestrator,"_finalize_openspec_after_done",finalize)
    ticket=await store.fetch_one("SELECT * FROM tickets WHERE id='q'")
    ticket["openspec_stage"]="applied"
    data=await ticket_detail.detail(store,"q","q",ticket,AsyncMock(return_value=None),finalize=False)
    assert data["status"]=="deployed"
    finalize.assert_not_called()
