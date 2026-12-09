"""假引擎目录中的模板文件，验证复制结果和非空目标保护。"""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from plugins.ue5.actions import instantiate_ue_template as template


@pytest.mark.asyncio
async def test_template_copy_skips_assets_and_preserves_nonempty_target(tmp_path, monkeypatch):
    src = tmp_path / "Templates" / "Starter"
    (src / "Content").mkdir(parents=True)
    (src / "Content" / "Mesh.uasset").write_bytes(b"fake content")
    (src / "source.cpp").write_text("int answer;", encoding="utf8")
    engine = SimpleNamespace(path=str(tmp_path), has_editor=True, has_ubt=True, version="5.4.1", type="source",
                             engine_association="")
    monkeypatch.setattr(template, "verify_engine", lambda path: engine)
    monkeypatch.setattr(template, "get_templates_dir", lambda path: src.parent)
    dest = tmp_path / "project"
    ctx = dict(engine_path=str(tmp_path), target_dir=str(dest), template_name="Starter",
               project_name="Demo", copy_content_assets=False, log_callback=AsyncMock(side_effect=RuntimeError("offline")))
    action = template.InstantiateUETemplateAction()
    result = await action.run(ctx)
    assert result.success and (result.data["files_created"],result.data["files_skipped"]) == (1,1)
    assert result.data["files"] == {"source.cpp":"int answer;"}
    assert json.loads((dest / "Demo.uproject").read_text("utf8"))["EngineAssociation"] == "5.4"
    assert not (dest / "Content").exists()
    (dest / "source.cpp").write_text("keep mine", encoding="utf8")
    assert not (await action.run(ctx)).success and (dest / "source.cpp").read_text("utf8") == "keep mine"
