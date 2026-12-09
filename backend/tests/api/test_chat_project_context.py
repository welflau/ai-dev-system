"""聊天提示只引用一次选定的仓库文档，并保留项目资料和图片输出目录。"""
import pytest

import config
from api import chat
from database import Database
from git_manager import git_manager


@pytest.mark.asyncio
async def test_video_context_uses_unique_docs_and_lists_github_files(monkeypatch, tmp_path):
    db = Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        project = dict(id="p", name="试片", traits="category:video，pipeline:video", created_at="1", updated_at="1")
        await db.insert("projects", project)
        monkeypatch.setattr(chat, "db", db)
        monkeypatch.setattr(config, "BASE_DIR", tmp_path / "config")
        monkeypatch.setattr(git_manager, "_repo_path", lambda pid: tmp_path)
        for name, content in (("works/episode.md", "试片分镜"), ("docs/brief-web.md", "Next.js"),
                              (".git/scratch.md", "internal"), (".github/workflows/test.yml", "ci")):
            path = tmp_path / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text(content, encoding="utf-8")
        context = await chat._build_project_context("p", project)
        docs = context["key_files_content"]
        assert docs.count("试片分镜") == 1 and "Next.js" not in docs
        paths = context["file_tree"].replace("\\", "/")
        assert ".github/workflows/test.yml" in paths and ".git/scratch.md" not in paths
        prompt = chat._build_system_prompt(project, context)
        assert "导演制片" in prompt and "试片分镜" in prompt
        assert str(config.BASE_DIR / "generated-images") in prompt
    finally:
        await db.disconnect()
