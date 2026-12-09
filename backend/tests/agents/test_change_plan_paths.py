"""规划入口只使用临时仓库和预置模型答复。"""
from unittest.mock import AsyncMock
import pytest

from actions.plan_code_change import CodeChangePlan, PlanCodeChangeAction

pytestmark = pytest.mark.asyncio


async def test_importing_test_sees_actual_nested_fields_and_new_candidate_signatures(tmp_path, monkeypatch):
    source = "import { stepRace } from './physics.ts';\nimport { secret } from '../../outside';"
    physics = "export interface Race {\n  car: { x: number; z: number };\n}\nexport function stepRace(r: Race, dt: number) {\n doWork();\n}"
    repo = tmp_path / "repo"
    (repo / "race").mkdir(parents=True)
    (repo / "race/physics.ts").write_text("export const stale = 1;")
    (tmp_path / "outside.ts").write_text("export const secret = 1;")
    act = PlanCodeChangeAction()
    monkeypatch.setattr(act, "_plan", AsyncMock(return_value=CodeChangePlan(
        files_to_modify=["race/physics.ts", "race/check.ts"])))
    edit = AsyncMock(side_effect=[physics, "new test"])
    monkeypatch.setattr(act, "_modify_file", edit)
    await act.run({"repo_path": str(repo), "existing_code": {"race/check.ts": source}})
    hint = edit.await_args.args[2]
    assert "car: { x: number;" in hint and "stepRace(r: Race, dt: number)" in hint
    assert "stale" not in hint and "secret" not in hint and "doWork()" not in hint


@pytest.mark.parametrize("tail,accepted", [("export const ready = true;", True),
                                           ("<tool_calls>read</tool_calls>", False)])
async def test_retry_only_bad_file_after_cli_returns_tool_markup(tail, accepted):
    client = AsyncMock()
    client.chat.side_effect = ["<system-reminder>read first</system-reminder>", tail]
    action = PlanCodeChangeAction(llm_client=client)
    result = await action._modify_file("race/app.ts", "const before = 1;", "replace entry", "remake")
    assert result == (tail if accepted else "")
    assert client.chat.await_count == 2
    assert "race/app.ts" in client.chat.await_args.args[0][0]["content"]


async def test_qualified_track_type_path_is_not_redirected_to_the_scene(tmp_path, monkeypatch):
    action = PlanCodeChangeAction()
    types = tmp_path / "src/types/track.ts"
    types.parent.mkdir(parents=True)
    types.write_text("export type Point = number", encoding="utf8")
    mesh_path = "src/track/Track.ts"
    edit = AsyncMock(return_value="export type Point = [number, number]")
    monkeypatch.setattr(action, "_modify_file", edit)
    monkeypatch.setattr(action, "_plan", AsyncMock(return_value=CodeChangePlan(files_to_modify=["src/types/track.ts"])))
    result = await action.run({"repo_path": str(tmp_path), "existing_code": {mesh_path: "export class Track {}"},
                               "existing_files": [mesh_path, "src/types/track.ts"]})
    assert result.success and set(result.files) == {"src/types/track.ts"}
    assert edit.await_args.args[:2] == ("src/types/track.ts", types.read_text(encoding="utf8"))
    assert action._resolve_path("src/types/track.ts", [mesh_path]) == ""


async def test_compiler_repair_reads_full_source_and_skips_unrelated_files(tmp_path, monkeypatch):
    patch = PlanCodeChangeAction()
    (tmp_path / "main.py").write_text("complete original", encoding="utf8")
    edit = AsyncMock(return_value="fixed")
    monkeypatch.setattr(patch, "_modify_file", edit)
    plan = AsyncMock(side_effect=AssertionError("unrelated planning"))
    monkeypatch.setattr(patch, "_plan", plan)
    result = await patch.run({"repo_path": str(tmp_path), "existing_code": {"main.py": "shortened"},
                              "compile_errors": [{"file": "main.py", "line": 3, "msg": "bad value"}]})
    assert result.success and result.files == {"main.py": "fixed"}
    assert edit.await_args.args[:2] == ("main.py", "complete original")
    assert "bad value" in edit.await_args.args[2]
    plan.assert_not_awaited()


async def test_plan_keeps_existing_sources_and_generates_a_missing_modified_file(tmp_path, monkeypatch):
    action = PlanCodeChangeAction()
    plan = CodeChangePlan(files_to_modify=["src/main.py", "missing.py"], files_to_create=["tests/skip.py", "new.py"])
    monkeypatch.setattr(action, "_plan", AsyncMock(return_value=plan))
    edit = AsyncMock(return_value="edited")
    make = AsyncMock(side_effect=lambda path, *args: "new " + path)
    monkeypatch.setattr(action, "_modify_file", edit)
    monkeypatch.setattr(action, "_generate_file", make)
    result = await action.run({"repo_path": str(tmp_path), "ticket_title": "改功能", "existing_code": {"src/main.py": "before"}})
    assert result.files == {"src/main.py": "edited", "missing.py": "new missing.py", "new.py": "new new.py",
                            "tests/skip.py": "new tests/skip.py"}
    assert edit.await_args.args[1] == "before" and "改功能" in edit.await_args.args[2]
    assert result.data["dev_result"]["plan"] == plan.model_dump()


async def test_no_change_does_not_claim_existing_files(monkeypatch):
    action = PlanCodeChangeAction()
    monkeypatch.setattr(action, "_plan", AsyncMock(return_value=CodeChangePlan(files_unchanged=["index.html"])))
    result = await action.run({"existing_code": {"index.html": "existing", "personal.txt": "unrelated"}})
    assert not result.success and not result.files


async def test_failed_modification_discards_the_partial_candidate(monkeypatch):
    action = PlanCodeChangeAction()
    plan = CodeChangePlan(files_to_create=["added.js"], files_to_modify=["entry.js"])
    monkeypatch.setattr(action, "_plan", AsyncMock(return_value=plan))
    monkeypatch.setattr(action, "_generate_file", AsyncMock(return_value="let ready = true;"))
    monkeypatch.setattr(action, "_modify_file", AsyncMock(return_value=""))
    result = await action.run({"existing_code": {"entry.js": "old"}})
    assert not result.success and not result.files and "entry.js" in result.error


async def test_only_a_now_valid_candidate_from_the_same_scope_can_be_retried(tmp_path):
    from actions.candidate_tree import delivery_scope, recheckable_candidate
    files = {"index.html": '<script src="src/view.js"></script>',
             "src/view.js": """/* Example: require('./src/view.js') */
const note = "import './not-code.js'"; require('./model.js');"""}
    ctx = {"ticket_id": "t", "project_id": "p", "ticket_description": "first", "repo_path": str(tmp_path)}
    ctx["_rejected_candidate"] = {"status": "development_failed", "files": files, "dev_result": {"files": files},
                                  "candidate_scope": delivery_scope(ctx),
                                  "self_test": {"passed": False, "checks": [{"name": "入口依赖", "passed": False}]}}
    assert recheckable_candidate(ctx) is None
    files["src/model.js"] = "module.exports = {};"
    assert recheckable_candidate(ctx)["files"] == files and not list(tmp_path.iterdir())
    assert recheckable_candidate({**ctx, "ticket_description": "new scope"}) is None
