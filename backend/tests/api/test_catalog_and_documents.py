"""用目录、上传流和内存替身固定项目目录清单及文档导入的约定。"""
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock
import json

import pytest
from fastapi import HTTPException, UploadFile

from api import agents, projects

pytestmark = pytest.mark.asyncio


async def test_agent_without_python_source_keeps_catalog_available(monkeypatch):
    import orchestrator
    from actions import host_operations
    agent = SimpleNamespace(list_actions=lambda: ["native", "missing"], react_mode="single", watch_actions=[])
    host = SimpleNamespace(agents={"DevAgent": agent}, _agent_status={})
    native = SimpleNamespace(run=len, description="native tool")
    monkeypatch.setattr(orchestrator, "orchestrator", host)
    monkeypatch.setattr(host_operations, "catalog_action", lambda name: native if name == "native" else None)
    dev, chat = (await agents.list_agents())["agents"]
    native_view, missing_view = dev["actions"]
    assert native_view["prompt_preview"] == "native tool"
    assert native_view["schema"]["mode"] == "legacy" and missing_view["schema"]["mode"] == "unknown"
    assert chat["name"] == "ChatAssistant" and chat["actions"] == []


async def test_documents_write_only_after_all_names_validate(monkeypatch):
    git = SimpleNamespace(deliver=AsyncMock(return_value={"commit_hash":"abc", "pushed":True}))
    monkeypatch.setattr(projects, "git_manager", git)
    monkeypatch.setattr(projects, "_ensure_git_path", lambda project: None)
    monkeypatch.setattr(projects.project_repo, "get_project", AsyncMock(return_value={"id": "p"}))
    def upload(name):
        return UploadFile(filename=name, file=BytesIO(b"text"))
    with pytest.raises(HTTPException) as error:
        await projects.upload_docs_to_project("p", [upload("spec.md"), upload("nested/name.md")])
    assert error.value.status_code == 400
    git.deliver.assert_not_awaited()
    result = await projects.upload_docs_to_project("p", [upload("设计.md")])
    assert result == {"saved": ["docs/Design/设计.md"], "commit": "abc", "push_success": True, "count": 1}


async def test_mcp_inventory_groups_without_exposing_private_config(tmp_path, monkeypatch):
    import mcp_client
    runtime = SimpleNamespace(get_status=lambda: {"servers": {"duplicate": {}}}, _servers={})
    configs = {"duplicate": {}, "project-tool": {"_source": "claude", "headers": {"private": "fixture"}},
               "extension": {"_source": "plugin:cursor", "_plugin": "example"},
               "personal": {"_source": "user:codebuddy"}}
    monkeypatch.setattr(mcp_client, "mcp_client", runtime)
    monkeypatch.setattr(mcp_client, "_load_project_mcp_config", lambda root: configs)
    monkeypatch.setattr(mcp_client, "sniff_project_http_mcp_servers", AsyncMock(return_value={}))
    monkeypatch.setattr(projects.project_repo, "get_repo_path", AsyncMock(return_value=str(tmp_path)))
    monkeypatch.setattr(projects.pack_records, "project_names", AsyncMock(return_value=["example"]))
    monkeypatch.setattr(projects, "pack_manager", lambda: SimpleNamespace(root=tmp_path))
    folder = tmp_path / "example/shared/mcps"
    folder.mkdir(parents=True)
    (folder / "tools.json").write_text(json.dumps({"packed": {"command": "local"}}), encoding="utf8")
    result = await projects.get_project_mcp_all("p")
    assert [row["name"] for row in result["all"]] == ["duplicate", "project-tool", "extension", "personal", "packed"]
    assert result["counts"]["user"] == result["counts"]["plugin"] == result["counts"]["cursor"] == 1
    assert "headers" not in result["project"][0] and result["project"][0]["command"] == ""


async def test_pack_detail_keeps_shared_rules_and_target_scope(tmp_path, monkeypatch):
    monkeypatch.setattr(projects, "pack_manager", lambda: SimpleNamespace(root=tmp_path))
    pack = tmp_path / "example"
    (pack / "shared").mkdir(parents=True)
    (pack / "claude/commands").mkdir(parents=True)
    (pack / "pack.json").write_text('{"targets":["claude"]}', encoding="utf8")
    (pack / "shared/rules.md").write_text("shared content", encoding="utf8")
    (pack / "claude/commands/run.md").write_text("---\nname: Run it\n---\nbody", encoding="utf8")
    card = await projects.get_pack_detail("example")
    assert card["meta"]["targets"] == ["claude"]
    rule, = card["categories"]["rules"]
    command, = card["categories"]["commands"]
    assert (rule["scope"], rule["content"]) == ("shared", "shared content")
    assert (command["scope"], command["name"], command["file"]) == ("claude", "Run it", "commands/run.md")


async def test_lazy_tree_preserves_depth_order_and_total(tmp_path, monkeypatch):
    from api import repos
    repo = {"key": "r", "path": str(tmp_path), "name": "repo", "vcs": "git"}
    monkeypatch.setattr(repos, "_resolve_repo", AsyncMock(return_value=repo))
    monkeypatch.setattr(repos, "_MAX_ENTRIES", 2)
    (tmp_path / "Z").mkdir()
    (tmp_path / "Z/nested").touch()
    for name in ("B", "a", ".hidden"):
        (tmp_path / name).touch()
    first = await repos.get_repo_tree("p", "r")
    assert first["truncated"] and first["total"] == 3
    folder, file = first["entries"]
    assert folder["has_children"] and "children" not in folder and file["name"] == "a"
    deep = await repos.get_repo_tree("p", "r", depth=2)
    assert [f["path"] for f in deep["entries"][0]["children"]] == ["Z/nested"]


async def test_refresh_only_emits_public_progress(tmp_path, monkeypatch):
    from services import lightai_refresh
    async def lines():
        for line in (b"private helper diagnostic", b"UPDATED:fixture-value"):
            yield line
    def proc():
        return SimpleNamespace(stdout=lines(), wait=AsyncMock(), returncode=0)
    monkeypatch.setattr(lightai_refresh, "_run", AsyncMock(side_effect=[proc(), proc()]))
    applied = []
    monkeypatch.setattr(lightai_refresh, "_apply", lambda *args: applied.append(args[-1]))
    events = [json.loads(chunk.removeprefix("data: ")) async for chunk in
              lightai_refresh.stream(tmp_path / "stub.py", "unused", None, tmp_path)]
    assert [event["type"] for event in events] == ["line", "start", "done"]
    assert events[-1] == {"type": "done"} and applied == ["fixture-value"]
    assert not any(text in repr(events) for text in ("fixture-value", "private helper", "unused"))


async def test_playtest_returns_before_action_and_caps_event_results(monkeypatch):
    import asyncio
    from api import ue_framework
    from plugins import registry
    from services import ue_project_runs
    started, release, finished = asyncio.Event(), asyncio.Event(), asyncio.Event()
    emissions = []
    async def publish(project, event, data):
        emissions.append((project, event, data))
        if event == "ue_playtest_result":
            finished.set()
    async def run(context):
        started.set()
        await release.wait()
        await context["log_callback"]("mock editor")
        return SimpleNamespace(data={"status": "ok", "tests": list(range(30)), "screenshots": list(range(15))})
    monkeypatch.setattr(registry, "require_action", lambda name: SimpleNamespace(run=run))
    monkeypatch.setattr(ue_project_runs.events.event_manager, "publish_to_project", publish)
    res = await ue_framework.run_playtest("proj", ue_framework.PlaytestRequest(test_filter="Suite."))
    assert res["status"] == "started"
    await asyncio.wait_for(started.wait(), 2)
    assert not finished.is_set()
    release.set()
    await asyncio.wait_for(finished.wait(), 2)
    assert [x[1] for x in emissions] == ["ue_playtest_started", "ue_playtest_log", "ue_playtest_result"]
    assert emissions[0][2]["test_filter"] == "Suite."
    assert len(emissions[-1][2]["tests"]) == 20 and len(emissions[-1][2]["screenshots"]) == 10


async def test_document_analysis_clips_prompt_and_preserves_default_fields(monkeypatch):
    import llm_client
    model = SimpleNamespace(chat_json=AsyncMock(return_value={"name": "brief"}))
    monkeypatch.setattr(llm_client, "llm_client", model)
    files = [UploadFile(filename="notes.md", file=BytesIO(b"x" * 21000)),
             UploadFile(filename="README", file=BytesIO(b"design"))]
    result = await projects.analyze_docs(files)
    assert (result["name"], result["doc_count"], result["core_features"]) == ("brief", 2, [])
    prompt = model.chat_json.await_args.args[0][0]["content"]
    assert "x" * 20000 in prompt and "x" * 20001 not in prompt and "design" in prompt
