"""Project-scoped writes after a chat user confirms a bug or exports a document."""
import logging
import re
from pathlib import Path
from fastapi import HTTPException

import utils
from git_policy import policy_for, DeliveryConflict
from repositories import bugs as bug_repo

logger = logging.getLogger("api.chat")


async def create_bug(db, project_id, req):
    # 将图片 URL 以 Markdown 形式追加到描述末尾
    description = req.description
    if req.images:
        img_md = "\n\n" + "\n\n".join(
            f"![截图 {i+1}]({url})" for i, url in enumerate(req.images)
        )
        description = description + img_md

    bug_id = utils.generate_id("bug")
    now = utils.now_iso()
    bug = await bug_repo.create(db, {
        "id": bug_id,
        "project_id": project_id,
        "requirement_id": req.requirement_id,
        "title": req.title,
        "description": description,
        "priority": req.priority,
        "status": "open",
        "version_id": None,
        "fix_notes": None,
        "created_at": now,
        "updated_at": now,
        "fixed_at": None,
    })
    if bug is None:
        raise HTTPException(404, "需求不存在")
    logger.info("🐛 BUG 已创建（来自聊天）: %s [%s]", req.title, bug_id)
    return {
        "type": "bug_created",
        "bug_id": bug_id,
        "message": f"BUG「{req.title}」已创建",
        "bug": bug,
    }


async def save_document(git, project_id, project, req):
    # 安全过滤文件名（允许 docs/ 前缀 + 英文文件名）
    safe_path = re.sub(r'[^\w\-./]', '', req.filename).lstrip('/')
    if not safe_path.endswith('.md'):
        safe_path += '.md'

    try:
        result = await git.deliver(project_id, {safe_path:req.content}, f"[Doc] 保存聊天导出: {safe_path}",
                                   author="ChatAssistant", policy=policy_for(project))
        commit_hash = result["commit_hash"]
        logger.info("💾 聊天内容已保存到仓库: %s (commit: %s)", safe_path, commit_hash)
        if req.session_id:
            try:
                from materials.registry import material_registry
                await material_registry.attach(
                    session_id=req.session_id,
                    project_id=project_id,
                    name=Path(safe_path).name,
                    origin="export",
                    content=req.content.encode("utf-8"),
                    mime="text/markdown",
                    status="promoted",
                    promoted_sink="repo",
                    promoted_id=safe_path,
                    metadata={"path": safe_path, "commit": commit_hash},
                )
            except Exception as _e:
                logger.debug("登记导出文档失败: %s", _e)
        return {"status": "ok", "path": safe_path, "commit": commit_hash}
    except DeliveryConflict as e:
        raise HTTPException(409, str(e)) from e
    except Exception as e:
        logger.error("保存到仓库失败: %s", e)
        raise HTTPException(500, f"保存失败: {str(e)}")
