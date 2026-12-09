"""目录探测使用临时工作区。未注册项目才看磁盘证据；推荐手动模式要真的找到代码。"""
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import HTTPException

import database
import vcs_detector
from api import projects
from actions.chat.detect_project_type import ProjectTypeDetectorAction

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def scan(tmp_path, monkeypatch):
    store = database.Database(":memory:")
    await store.connect()
    try:
        await store.init_tables()
        monkeypatch.setattr(database, "db", store)
        monkeypatch.setattr(projects, "db", store)
        monkeypatch.setattr(vcs_detector, "detect_vcs", AsyncMock(return_value=vcs_detector.VCSType.NONE))
        monkeypatch.setattr(vcs_detector, "scan_project_paths", AsyncMock(return_value=[]))
        yield tmp_path, store
    finally:
        await store.disconnect()


async def test_empty_directory_auto_nested_source_manual(scan):
    path, store = scan
    blank = await projects.scan_directory({"path": str(path)})
    assert blank["suggested_mode"] == "auto"
    assert blank["root_vcs"] == "none" and not blank["already_exists"]
    (path / "node_modules").mkdir()
    (path / "node_modules" / "generated.js").write_text("", encoding="utf8")
    assert (await projects.scan_directory({"path": str(path)}))["suggested_mode"] == "auto"
    (path / "src").mkdir()
    (path / "src" / "main.py").write_text("pass", encoding="utf8")
    assert (await projects.scan_directory({"local_path": str(path)}))["suggested_mode"] == "manual"


async def test_no_engine_association_does_not_pick_arbitrary_install(scan, monkeypatch):
    from services import project_scan
    path, _ = scan
    engines = path / "installs"
    (engines / "UE_5.6").mkdir(parents=True)
    monkeypatch.setattr(project_scan, "_ENGINES", (engines,))
    manifest = path / "Mock.uproject"
    manifest.write_text("{}", encoding="utf8")
    unknown = await projects.scan_directory({"path": str(path)})
    assert "engine_path" not in unknown and "engine_path_warning" in unknown
    manifest.write_text('{"EngineAssociation":"5.6"}', encoding="utf8")
    known = await projects.scan_directory({"path": str(path)})
    assert known["engine_path"] == str(engines / "UE_5.6") and known["engine_type"] == "UE5"


async def test_package_name_and_trait_evidence_shared_with_action(scan):
    path, _ = scan
    (path / "package.json").write_text('{"name":"test-widget","dependencies":{"react":"1"}}', encoding="utf8")
    result = await projects.scan_directory({"path": str(path)})
    assert result["project_name"] == "Test Widget"
    data = (await ProjectTypeDetectorAction().run({"repo_path":str(path)})).data
    assert result["detected_traits"] == [{k:c[k] for k in ("trait","confidence","evidence")} for c in data["candidates"]]
    assert result["detected_traits"] and result["suggested_preset"] == data["suggested_preset"]
    detected = await projects.detect_local_project({"local_path":str(path)})
    assert detected["detected_traits"] == result["detected_traits"]


async def test_registered_path_short_circuits_and_invalid_paths_keep_http_errors(scan):
    path, store = scan
    await store.insert("projects", dict(id="p", name="旧项目", git_repo_path=str(path),
                       created_at="2026-11-27", updated_at="2026-11-27"))
    assert await projects.scan_directory({"path":str(path)}) == {
            "already_exists":True, "project_id":"p", "project_name":"旧项目", "path":str(path)}
    vcs_detector.detect_vcs.assert_not_awaited()
    for body, code in (({}, 400), ({"path":str(path / "missing")}, 404)):
        with pytest.raises(HTTPException) as err:
            await projects.scan_directory(body)
        assert err.value.status_code == code
