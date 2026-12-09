"""
AI 自动开发系统 - 外部 AI 编辑器会话 API（只读）

目前只支持 Cursor；按同一 provider 接口可扩展 CodeBuddy / WorkBuddy。
路由前缀和 projects / plugins 对齐（/api/projects/{project_id}/...）。
"""
from __future__ import annotations

import json as _json
import logging
import asyncio
from services import external_session_import as importer
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from repositories import projects as project_repo
from database import db
from external_sessions import PROVIDERS
from external_sessions.cursor import _sniff_image_mime

logger = logging.getLogger("api.external_sessions")

router = APIRouter(prefix="/api/projects", tags=["external-sessions"])


async def _collect_candidate_roots(project_id: str) -> list[str]:
    """
    从 projects 表拿 git_repo_path + extra_paths，拼成候选根目录列表。
    和 backend/actions/chat/load_skill.py:197-210 的套路一致，这里本地化。
    """
    row = await project_repo.workspace_paths(db, project_id)
    if not row:
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    roots: list[str] = []
    if row.get("git_repo_path"):
        roots.append(row["git_repo_path"])
    try:
        extra = _json.loads(row.get("extra_paths") or "[]")
        roots += [
            p["path"]
            for p in extra
            if isinstance(p, dict) and p.get("path")
        ]
    except Exception as e:
        logger.debug("parse extra_paths failed for %s: %s", project_id, e)
    return roots


@router.get("/{project_id}/external-sessions")
async def list_external_sessions(project_id: str, provider: str = "cursor", q: str = ""):
    """
    列出该项目下指定 provider 的所有会话（按 updated_at 倒序）。
    - 项目没设 git_repo_path 且 extra_paths 为空：返回 roots:[]，sessions:[]（前端据此显示空态）
    - provider 没装（Cursor User 目录不存在）：provider_available=False，sessions:[]
    - q 非空：标题 / 副标题 / 消息正文任一命中才留下；正文命中带 extra.match_snippet
    """
    p = PROVIDERS.get(provider)
    if not p:
        raise HTTPException(status_code=400, detail=f"unknown provider: {provider}")
    roots = await _collect_candidate_roots(project_id)
    sessions = await asyncio.to_thread(p.list_sessions, roots, query=(q or "").strip()) if roots else []
    return {
        "provider": provider,
        "provider_available": getattr(p, "available", True),
        "roots": roots,
        "sessions": [s.model_dump() for s in sessions],
    }


async def _visible_detail(project_id, provider, session_id):
    roots = await _collect_candidate_roots(project_id)
    detail = await asyncio.to_thread(provider.get_session, session_id, roots) if roots else None
    if detail is None:
        raise HTTPException(404, f"session not found: {session_id}")
    return detail


@router.get("/{project_id}/external-sessions/{provider}/{session_id}")
async def get_external_session(project_id: str, provider: str, session_id: str):
    """返回当前项目工作目录内的外部会话。"""
    p = PROVIDERS.get(provider)
    if not p:
        raise HTTPException(status_code=400, detail=f"unknown provider: {provider}")
    detail = await _visible_detail(project_id, p, session_id)
    return detail.model_dump()


@router.get("/{project_id}/external-sessions/{provider}/{session_id}/images/{image_id}")
async def get_external_session_image(project_id: str, provider: str, session_id: str, image_id: str):
    """返回消息里附带图片的原始字节（粘贴截图等）。image_id 来自 ExternalMessage.images[*].uuid。"""
    p = PROVIDERS.get(provider)
    if not p:
        raise HTTPException(status_code=400, detail=f"unknown provider: {provider}")
    detail = await _visible_detail(project_id, p, session_id)
    if not any(img.get("uuid") == image_id for m in detail.messages for img in (m.images or []) if isinstance(img, dict)):
        raise HTTPException(404, f"image not found: {image_id}")
    get_image = getattr(p, "get_image", None)
    path = await asyncio.to_thread(get_image, session_id, image_id) if get_image else None
    if not path:
        raise HTTPException(status_code=404, detail=f"image not found: {image_id}")
    mime = await asyncio.to_thread(_sniff_image_mime, Path(path))
    if not mime.startswith("image/"):
        raise HTTPException(404, f"image not found: {image_id}")
    return FileResponse(path, media_type=mime)


# ==================== 导入外部会话为 ADS 聊天会话 ====================

class ImportExternalSessionRequest(BaseModel):
    scope: str = Field(default="all", description="all | last_n | last_days")
    n: Optional[int] = Field(default=None, description="scope=last_n 时取最近 N 条")
    days: Optional[int] = Field(default=None, description="scope=last_days 时取最近 N 天")


@router.post("/{project_id}/external-sessions/{provider}/{session_id}/import")
async def import_external_session(
    project_id: str,
    provider: str,
    session_id: str,
    req: ImportExternalSessionRequest,
):
    """把一段外部会话整体导入为新的 ADS 聊天会话（文字 + 图片作为历史注入）。"""
    p = PROVIDERS.get(provider)
    if not p:
        raise HTTPException(status_code=400, detail=f"unknown provider: {provider}")
    detail = await _visible_detail(project_id, p, session_id)
    try:
        return await importer.import_history(db, project_id, provider, p, detail, req)
    except importer.EmptyHistory as exc:
        raise HTTPException(400, str(exc)) from exc
