"""插件选择优先用显式 traits；缺失时读该项目的持久化配置。"""
import json
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from plugins import registry


@pytest.mark.asyncio
async def test_evidence_uses_requested_project_and_honors_explicit_traits(patched_db, seed_data, tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "PLUGIN_ROOT", tmp_path)
    for name in ("edition", "video"):
        root = tmp_path / name
        root.mkdir()
        (root / "acceptance.py").touch()
        (root / "plugin.json").write_text(json.dumps({"required_traits": {"all_of": [name]}}))
        hook = AsyncMock(return_value={"evidence": name})
        monkeypatch.setitem(sys.modules, f"plugins.{name}.acceptance", SimpleNamespace(build_acceptance_evidence=hook))
    await patched_db.update("projects", {"traits": '["video"]'}, "id=?", ("proj-001",))
    assert await registry.build_plugin_acceptance_evidence({"project_id": "proj-001"}) == {"evidence": "video"}
    assert await registry.build_plugin_acceptance_evidence(
        {"project_id": "proj-001", "project_traits": ["edition"]}) == {"evidence": "edition"}
