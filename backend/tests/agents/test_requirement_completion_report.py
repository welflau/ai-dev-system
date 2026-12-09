"""报告正文、仓库输出、入库和内省都绑定同一需求，不使用真实 Git。"""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
import pytest
from orchestration import reporting
from api import knowledge


@pytest.mark.asyncio
async def test_report_persists_same_markdown_even_when_git_is_unavailable(tmp_path, monkeypatch):
    rid = "REQ-000123"
    req = dict(id=rid, title="交付", created_at="2026-01-01T12:00:00", completed_at="2026-01-01T13:30:00")
    monkeypatch.setattr(reporting.requirement_repo, "get_by_id", AsyncMock(return_value=req))
    monkeypatch.setattr(reporting.project_repo, "get_project", AsyncMock(return_value={"name":"示例项目"}))
    monkeypatch.setattr(reporting.ticket_repo, "list_for_requirement", AsyncMock(return_value=[{"title":"检查","status":"done"}]))
    git = reporting.git_manager
    monkeypatch.setattr(git, "_repo_path", Mock(return_value=tmp_path))
    monkeypatch.setattr(git, "get_log", AsyncMock(return_value=[]))
    write = AsyncMock(side_effect=OSError("offline"))
    monkeypatch.setattr(git, "deliver", write)
    insight = AsyncMock()
    monkeypatch.setattr(knowledge, "_upsert_knowledge_index", insight)
    store = SimpleNamespace(fetch_all=AsyncMock(side_effect=[[{"type":"report","name":"交付清单"}],
        [{"action":"create","detail":"普通文字"}]]), fetch_one=AsyncMock(return_value={"count":1,"total_ms":1200}),
        insert=AsyncMock())
    orch = SimpleNamespace(_log=AsyncMock())
    await reporting.generate_requirement_report(orch, store, "project", rid)
    [(path, md)] = write.await_args.args[1].items()
    assert path == "docs/000123/REPORT.md"
    assert all(text in md for text in ["1.5 小时", "交付清单","普通文字","示例项目","检查"])
    kind, artifact = store.insert.await_args.args
    assert kind == "artifacts" and artifact["content"] == md and artifact["path"] == path
    assert json.loads(artifact["metadata"]) == {"ticket_count":1,"artifact_count":1}
    assert insight.await_args.args[1] == "insight__req_000123_retrospective.md"
