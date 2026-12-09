"""报错后自动检索知识库（Agent 处理流程）。

"""

import pytest


def test_build_error_search_query_extracts_git_terms():
    from actions.chat.search_knowledge import build_error_search_query
    q = build_error_search_query(
        "代码已提交但未推送到远端。blocked_main",
        tool_name="git:push_failed",
        extra="blocked_main",
    )
    low = q.lower()
    assert "git" in low
    assert "push" in low


@pytest.mark.asyncio
async def test_lookup_error_playbook_hits_git_faq(patched_db):
    from actions.chat.search_knowledge import lookup_error_playbook

    await patched_db.execute(
        "INSERT INTO knowledge_index (project_id, filename, content, updated_at) "
        "VALUES (?, ?, ?, ?)",
        (
            None,
            "sys_docs__FAQ-git-push失败.md",
            "Git Push 失败：不要让用户自己找原因。系统禁止 Agent 直接推送到 main。"
            "原因 blocked_main 时应点「推送到远端」。",
            "2026-08-17T00:00:00Z",
        ),
    )
    hits = await lookup_error_playbook(
        "未推送到远端（保护策略）",
        project_id="PRJ-test",
        tool_name="git:push_failed",
        extra="blocked_main",
    )
    assert hits, "报错后应命中 Git Push FAQ"
    assert any("git-push" in (h.get("display_name") or "").lower()
               or "git" in (h.get("display_name") or "").lower()
               for h in hits)


@pytest.mark.asyncio
async def test_skip_search_knowledge_tool(patched_db):
    from actions.chat.search_knowledge import lookup_error_playbook

    hits = await lookup_error_playbook(
        "anything",
        tool_name="search_knowledge",
    )
    assert hits == []
