"""在临时项目目录中验证创建结果与持久化配置，所有 Git、模型和 UCP 副作用替换成桩。"""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock,Mock

import pytest
import pytest_asyncio
from fastapi import HTTPException

from api import projects
from database import Database
from models import ProjectCreate
from services import project_creation as creation


@pytest_asyncio.fixture
async def env(monkeypatch,tmp_path):
    db=Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        monkeypatch.setattr(projects,"db",db)
        git=Mock(REPO_DIRS=("src","docs"))
        git._run_git=AsyncMock(return_value=(0,"",""))
        git.push=AsyncMock(return_value=False)
        git.add_remote=AsyncMock()
        monkeypatch.setattr(creation,"git_manager",git)
        roadmap=AsyncMock()
        card=AsyncMock()
        deploy=Mock(return_value={"installed":True})
        monkeypatch.setattr(creation,"generate_roadmap",roadmap)
        monkeypatch.setattr(creation,"write_icebreak",card)
        monkeypatch.setattr(creation,"chat_api",lambda:SimpleNamespace(_save_chat_message=AsyncMock()))
        monkeypatch.setattr(creation,"deploy_ucp_to_project",deploy)
        monkeypatch.setattr(creation,"is_ue_project_path",lambda r,t:"engine:ue5" in t)
        yield db,tmp_path,git,roadmap,card,deploy
    finally:
        await asyncio.sleep(0)
        await db.disconnect()


@pytest.mark.asyncio
async def test_configuration_from_existing_workspace_reaches_db_response_and_onboarding(env):
    db,root,git,roadmap,card,deploy=env
    (root/".ads").mkdir()
    config='{"traits":["platform:web","engine:ue5"],"description":"已有项目说明"}'
    (root/".ads"/"config.json").write_text(config,encoding="utf8")
    (root/"README.md").write_text("original",encoding="utf8")
    created=await projects.create_project(ProjectCreate(name="demo",traits=["platform:web"],local_repo_path=str(root)))
    row=await db.fetch_one("SELECT traits,description FROM projects WHERE id=?",(created["id"],))
    assert json.loads(created["traits"])==json.loads(row["traits"])==["platform:web","engine:ue5"]
    assert created["description"]==row["description"]=="已有项目说明"
    assert created["ucp_deploy"]=={"installed":True} and not created["push_success"]
    assert (root/".ads"/"config.json").read_text(encoding="utf8")==config
    assert (root/"README.md").read_text(encoding="utf8")=="original"
    assert (created["git_workflow"], created["git_auto_push"]) == ("manual", 0)
    git._run_git.assert_not_awaited()
    git.push.assert_not_awaited()
    await asyncio.sleep(0)
    roadmap.assert_awaited_once_with(created["id"],"demo","已有项目说明",store=db)
    card.assert_not_awaited()
    deploy.assert_called_once()


@pytest.mark.asyncio
async def test_new_workspace_preserves_requested_description_and_writes_welcome_card(env):
    db,root,git,roadmap,card,deploy=env
    result=await projects.create_project(ProjectCreate(name="demo",description="我的说明",local_repo_path=str(root),
                                                    git_remotes=[{"name":"backup","url":"example-local"}]))
    assert result["description"]=="我的说明" and result["git_remote_url"]=="example-local"
    assert (result["git_workflow"], result["git_auto_push"]) == ("local", 0)
    git.push.assert_not_awaited()
    assert (root/".ads"/"config.json").is_file() and (root/"README.md").is_file()
    assert "ucp_deploy" not in result
    card.assert_awaited_once()
    assert card.await_args.args[0] is db and card.await_args.kwargs["repo_path"]==str(root)
    deploy.assert_not_called()


@pytest.mark.asyncio
async def test_git_policy_settings_round_trip_and_legacy_client(env):
    db, root, *_ = env
    result = await projects.create_project(ProjectCreate(name="demo", local_repo_path=str(root)))
    pid = result["id"]
    await projects.update_project_mode(pid, {"git_workflow":"managed", "git_auto_push":False})
    await projects.update_project_mode(pid, {"mode":"auto"})
    saved = await db.fetch_one("SELECT mode,git_workflow,git_auto_push FROM projects WHERE id=?", (pid,))
    assert saved == {"mode":"auto","git_workflow":"managed","git_auto_push":0}
    with pytest.raises(HTTPException):
        await projects.update_project_mode(pid, {"git_workflow":"local","git_auto_push":"false"})
    await projects.update_project_mode(pid, {"git_workflow":"manual","git_auto_push":True})
    saved = await db.fetch_one("SELECT mode,git_auto_push FROM projects WHERE id=?", (pid,))
    assert saved == {"mode":"manual","git_auto_push":0}


@pytest.mark.asyncio
async def test_db_failure_does_not_start_project_services(env):
    db,root,git,roadmap,card,deploy=env
    await db.execute("CREATE TRIGGER deny BEFORE INSERT ON projects BEGIN SELECT RAISE(ABORT,'save'); END")
    with pytest.raises(HTTPException) as error:
        await projects.create_project(ProjectCreate(name="demo",local_repo_path=str(root)))
    assert error.value.status_code==500
    assert not await db.fetch_one("SELECT id FROM projects WHERE name='demo'")
    card.assert_not_awaited()
    roadmap.assert_not_awaited()
    deploy.assert_not_called()
