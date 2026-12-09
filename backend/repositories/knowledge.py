"""知识库全文索引的持久化；传入调用方的数据库连接。"""
import logging
import os
from typing import Optional

from utils import now_iso

logger = logging.getLogger("knowledge.index")

_FILENAME_SCOPE_MAP = {
    "PRD.md": "planner",
    "UX设计.md": "ux",
    "视觉规范.md": "art",
    "asset_manifest.yaml": "art",
    "design_tokens.json": "art",
    "架构设计.md": "arch",
    "architecture.md": "arch",
    "test-report.md": "test",
    "code-review.md": "review",
    "acceptance-review.md": "review",
    "deploy.md": "deploy",
    "dev-notes.md": "dev",
}


def infer_agent_scope(filename: str) -> Optional[str]:
    """从文件名推断 agent_scope，用于 knowledge_index 分类检索"""
    basename = os.path.basename(filename)
    return _FILENAME_SCOPE_MAP.get(basename)


async def upsert_document(store, project_id: str | None, filename: str, content: str,
                          agent_scope: str | None = None):
    scope = agent_scope or infer_agent_scope(filename)
    try:
        if project_id is None:
            # SQLite 的唯一约束不比较 NULL；替换全局文档必须一起提交。
            async with store.transaction() as conn:
                await conn.execute("DELETE FROM knowledge_index WHERE project_id IS NULL AND filename=?", (filename,))
                await conn.execute(
                    """INSERT INTO knowledge_index (project_id, filename, content, updated_at, agent_scope)
                       VALUES (NULL, ?, ?, ?, ?)""", (filename, content, now_iso(), scope),
                )
        else:
            await store.execute(
                """INSERT INTO knowledge_index (project_id, filename, content, updated_at, agent_scope)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(project_id, filename) DO UPDATE SET
                   content=excluded.content, updated_at=excluded.updated_at, agent_scope=excluded.agent_scope""",
                (project_id, filename, content, now_iso(), scope),
            )
    except Exception:
        logger.warning("知识文档索引更新失败: %s", filename, exc_info=True)


async def replace_ticket_text(store, ticket_id: str, project_id: str, search_text: str):
    try:
        async with store.transaction() as conn:
            await conn.execute("DELETE FROM tickets_fts WHERE ticket_id=?", (ticket_id,))
            await conn.execute(
                "INSERT INTO tickets_fts(search_text, ticket_id, project_id) VALUES (?, ?, ?)",
                (search_text, ticket_id, project_id),
            )
    except Exception:
        logger.warning("工单搜索索引更新失败: %s", ticket_id, exc_info=True)


async def delete_document(store, project_id: str | None, filename: str):
    try:
        await store.execute(
            "DELETE FROM knowledge_index WHERE project_id IS ? AND filename=?", (project_id, filename),
        )
    except Exception:
        logger.warning("知识文档索引删除失败: %s", filename, exc_info=True)


async def search_snippets(store, match, project_id):
    return await store.fetch_all(
        """SELECT ki.id, ki.filename, ki.project_id,
                  snippet(knowledge_fts, 0, '**', '**', '...', 40) AS snippet
           FROM knowledge_fts
           JOIN knowledge_index ki ON knowledge_fts.rowid = ki.id
           WHERE knowledge_fts MATCH ?
             AND (ki.project_id = ? OR ki.project_id IS NULL)
           ORDER BY rank
           LIMIT 5""", (match, project_id),
    )


async def competitor_reports(store):
    return await store.fetch_all(
        """SELECT id, filename, title, summary, updated_at
           FROM planning_knowledge
           WHERE category = 'competitors'
           ORDER BY updated_at DESC LIMIT 50"""
    )


async def related_documents(store, query, project_id):
    return await store.fetch_all(
        """
                SELECT ki.filename, ki.confidence, ki.used_count,
                       snippet(knowledge_fts, 0, '', '', '...', 40) AS snippet
                FROM knowledge_fts
                JOIN knowledge_index ki ON knowledge_fts.rowid = ki.id
                WHERE knowledge_fts MATCH ?
                  AND (ki.project_id = ? OR ki.project_id IS NULL)
                ORDER BY rank
                LIMIT 5
            """,
        (query, project_id),
    )


async def increment_usage(store, record_id):
    return await store.execute(
        'UPDATE knowledge_index SET used_count = used_count + 1 WHERE id = ?',
        (record_id,),
    )


async def related_ticket_history(store, query, project_id):
    return await store.fetch_all(
        """
                SELECT t.title,
                       snippet(tickets_fts, 0, '', '', '...', 30) AS snippet,
                       (SELECT tl.detail FROM ticket_logs tl
                        WHERE tl.ticket_id = tf.ticket_id AND tl.action = 'reflection'
                        ORDER BY tl.created_at DESC LIMIT 1) AS reflection_detail
                FROM tickets_fts tf
                JOIN tickets t ON tf.ticket_id = t.id
                WHERE tickets_fts MATCH ?
                  AND tf.project_id = ?
                  AND t.status IN ('acceptance_passed','testing_done','deployed')
                ORDER BY rank
                LIMIT 3
            """,
        (query, project_id),
    )


async def check_search_index(store):
    return await store.execute(
        "INSERT INTO knowledge_fts(knowledge_fts) VALUES('integrity-check')",
    )


async def rebuild_search_index(store):
    return await store.execute(
        "INSERT INTO knowledge_fts(knowledge_fts) VALUES('rebuild')",
    )


async def finished_tickets_for_index(store):
    return await store.fetch_all(
        '\n'
        '            SELECT t.id, t.project_id, t.title, t.description,\n'
        '                   (SELECT tl.detail FROM ticket_logs tl\n'
        "                    WHERE tl.ticket_id = t.id AND tl.action = 'reflection'\n"
        '                    ORDER BY tl.created_at DESC LIMIT 1) AS reflection_detail\n'
        '            FROM tickets t\n'
        "            WHERE t.status IN ('acceptance_passed', 'testing_done', 'deployed', "
        "'development_done')\n"
        '        ',
    )
