"""为记忆面板合并数据库与只读的 CLI 文件；同名优先保留数据库记录。"""
import asyncio
import logging

import cli_file_memory
from repositories import memories, projects

logger = logging.getLogger(__name__)


async def panel(store, project_id, query, kind, limit):
    limit = min(200, limit) if limit >= 0 else 1
    rows = await memories.list_panel(store, project_id, query, kind, limit)
    items = [dict(row, source="ads", readonly=False) for row in rows]
    root = await projects.get_repo_path(store, project_id) if project_id != "__global__" else None
    if root and limit:
        try:
            files = await asyncio.to_thread(cli_file_memory.load_cli_file_memories, root, query=query or "",
                                            type_filter=kind or "", limit=limit)
        except (OSError, ValueError, UnicodeError):
            logger.warning("读取项目 CLI 记忆失败: %s", project_id, exc_info=True)
            files = []
        seen = {(row.get("title") or "").strip().casefold() for row in rows}
        for item in files:
            title = (item.get("title") or "").strip().casefold()
            if title and title in seen:
                continue
            items.append(item)
            seen.add(title)
    items.sort(key=lambda m: m.get("created_at") or "", reverse=True)
    visible = items[:limit]
    return {"memories":visible,"total":len(visible)}
