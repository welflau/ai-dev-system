"""
知识库管理 API
- 全局知识库：BASE_DIR/docs/                  （所有项目共享）
- 项目知识库：BASE_DIR/projects/{id}/docs/    （仅该项目使用）
- FTS5 全文索引：knowledge_index + knowledge_fts 表
"""
import asyncio
import logging
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, HTTPException, UploadFile, File
from pydantic import BaseModel

from repositories import projects as project_repo
from knowledge_documents import GLOBAL_DOCS_DIR, PROJECTS_DIR, docs_dir, safe_filename as _safe_filename
from repositories import knowledge as knowledge_index
from repositories import knowledge_catalog
from services import knowledge_catalog as catalog_service
from database import db
from services import knowledge_sync
from services.knowledge_sync import _check_injection, collect_repo_files as _collect_repo_files

logger = logging.getLogger("api.knowledge")

router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])

# ==================== 路径辅助 ====================

GLOBAL_DOCS_DIR.mkdir(exist_ok=True)

def _get_docs_dir(project_id: Optional[str]) -> Path:
    return docs_dir(project_id, global_dir=GLOBAL_DOCS_DIR, projects_dir=PROJECTS_DIR)


def _doc_info(path: Path) -> dict:
    stat = path.stat()
    return {
        "filename": path.name,
        "size": stat.st_size,
        "modified_at": stat.st_mtime,
    }


# ==================== FTS5 索引辅助 ====================

async def _upsert_knowledge_index(project_id: Optional[str], filename: str, content: str,
                                  agent_scope: Optional[str] = None):
    await knowledge_index.upsert_document(db, project_id, filename, content, agent_scope)


async def _upsert_tickets_fts(ticket_id: str, project_id: str, search_text: str):
    await knowledge_index.replace_ticket_text(db, ticket_id, project_id, search_text)


async def _delete_knowledge_index(project_id: Optional[str], filename: str):
    await knowledge_index.delete_document(db, project_id, filename)


# ==================== 列出文档 ====================

@router.get("/global")
async def list_global_docs():
    d = _get_docs_dir(None)
    files = sorted(d.glob("*.md"), key=lambda f: f.stat().st_mtime, reverse=True)
    return {"docs": [_doc_info(f) for f in files]}


@router.get("/system")
async def list_system_docs():
    """列出系统自身 docs/ 和 dev-notes/ 的索引文档（只读，来自 knowledge_index）"""
    return {"docs": await catalog_service.system_documents(db)}


@router.get("/projects/{project_id}")
async def list_project_docs(project_id: str):
    d = _get_docs_dir(project_id)
    files = sorted(d.glob("*.md"), key=lambda f: f.stat().st_mtime, reverse=True)
    return {"docs": [_doc_info(f) for f in files]}


# ==================== 特定路由（必须在通配 {filename} 路由之前）====================

@router.get("/search")
async def search_knowledge_get(q: str, project_id: str = None, limit: int = 5):
    """FTS5 全文搜索知识库（项目 + 全局）"""
    return await _do_search_knowledge(q, project_id, limit)


@router.get("/index")
async def list_knowledge_index(
    q: Optional[str] = None,
    scope: Optional[str] = None,
    project_id: Optional[str] = None,
    sort: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
):
    """浏览 knowledge_index / FTS 索引条目（可视化面板用）。

    scope: all | system | global | project
    q: 可选，走 FTS5 全文搜索并返回 snippet
    sort: updated | hits | rank（有 q 时默认 rank，否则默认 updated）
    """
    limit = max(1, min(int(limit or 50), 200))
    offset = max(0, int(offset or 0))
    scope = (scope or "all").strip().lower()
    if scope not in ("all", "system", "global", "project"):
        raise HTTPException(400, "scope 须为 all/system/global/project")
    q_stripped = (q or "").strip()
    sort = (sort or ("rank" if q_stripped else "updated")).strip().lower()
    if sort not in ("updated", "hits", "rank"):
        sort = "rank" if q_stripped else "updated"

    try:
        return await catalog_service.browse(db, q_stripped, scope, project_id, sort, limit, offset)
    except knowledge_catalog.CatalogSearchError as exc:
        raise HTTPException(500, f"搜索失败: {exc}") from exc


@router.get("/index/lookup")
async def lookup_knowledge_index(name: str, project_id: Optional[str] = None):
    """按显示名 / 文件名查找知识库条目（聊天链接点击用）。"""
    raw = (name or "").strip()
    if not raw:
        raise HTTPException(400, "name 不能为空")
    row = await catalog_service.lookup(db, raw, project_id)
    if row is None:
        raise HTTPException(404, f"未找到知识库文档：{raw}")
    return row


@router.get("/index/{doc_id}")
async def get_knowledge_index_doc(doc_id: int):
    """读取单条索引文档正文（主舞台查看器用，最长 200KB）"""
    doc = await catalog_service.document(db, doc_id)
    if doc is None:
        raise HTTPException(404, "索引条目不存在")
    return doc


async def _scan_config(project_id):
    project = await project_repo.knowledge_scan_config(db, project_id)
    if project is None:
        raise HTTPException(404, "项目不存在")
    try:
        return knowledge_sync.config(project)
    except ValueError as exc:
        raise HTTPException(400, "知识库扫描路径配置无效") from exc


async def _scan_source(project_id):
    root, paths = await _scan_config(project_id)
    if root is None or not await asyncio.to_thread(root.is_dir):
        raise HTTPException(400, "项目本地仓库路径不存在，请先配置")
    return root, paths


@router.get("/projects/{project_id}/scan-paths")
async def get_scan_paths(project_id: str):
    root, paths = await _scan_config(project_id)
    return await asyncio.to_thread(knowledge_sync.describe_paths, root, paths)


@router.get("/projects/{project_id}/sync-preview")
async def preview_sync(project_id: str):
    root, paths = await _scan_source(project_id)
    return await asyncio.to_thread(knowledge_sync.preview, root, paths)


# ==================== 读取文档内容（通配路由，必须在特定路由之后）====================

@router.get("/global/{filename}")
async def get_global_doc(filename: str):
    path = _get_docs_dir(None) / filename
    if not path.exists() or not path.is_file():
        raise HTTPException(404, "文档不存在")
    return {"filename": filename, "content": path.read_text(encoding="utf-8", errors="replace")}


@router.get("/projects/{project_id}/{filename}")
async def get_project_doc(project_id: str, filename: str):
    path = _get_docs_dir(project_id) / filename
    if not path.exists() or not path.is_file():
        raise HTTPException(404, "文档不存在")
    return {"filename": filename, "content": path.read_text(encoding="utf-8", errors="replace")}


# ==================== 保存文档（创建/更新） ====================

class DocBody(BaseModel):
    filename: str
    content: str


@router.put("/global")
async def save_global_doc(body: DocBody):
    fname = _safe_filename(body.filename)
    path = _get_docs_dir(None) / fname
    path.write_text(body.content, encoding="utf-8")
    await _upsert_knowledge_index(None, fname, body.content)
    return {"status": "ok", "filename": fname}


@router.put("/projects/{project_id}")
async def save_project_doc(project_id: str, body: DocBody):
    fname = _safe_filename(body.filename)
    path = _get_docs_dir(project_id) / fname
    path.write_text(body.content, encoding="utf-8")
    await _upsert_knowledge_index(project_id, fname, body.content)
    return {"status": "ok", "filename": fname}


# ==================== 上传文档 ====================

@router.post("/global/upload")
async def upload_global_doc(file: UploadFile = File(...)):
    fname = _safe_filename(file.filename or "document.md")
    content = (await file.read()).decode("utf-8", errors="replace")
    path = _get_docs_dir(None) / fname
    path.write_text(content, encoding="utf-8")
    await _upsert_knowledge_index(None, fname, content)
    return {"status": "ok", "filename": fname}


@router.post("/projects/{project_id}/upload")
async def upload_project_doc(project_id: str, file: UploadFile = File(...)):
    fname = _safe_filename(file.filename or "document.md")
    content = (await file.read()).decode("utf-8", errors="replace")
    path = _get_docs_dir(project_id) / fname
    path.write_text(content, encoding="utf-8")
    await _upsert_knowledge_index(project_id, fname, content)
    return {"status": "ok", "filename": fname}


# ==================== 删除文档 ====================

@router.delete("/global/{filename}")
async def delete_global_doc(filename: str):
    path = _get_docs_dir(None) / filename
    if not path.exists():
        raise HTTPException(404, "文档不存在")
    path.unlink()
    await _delete_knowledge_index(None, filename)
    return {"status": "ok"}


@router.delete("/projects/{project_id}/{filename}")
async def delete_project_doc(project_id: str, filename: str):
    path = _get_docs_dir(project_id) / filename
    if not path.exists():
        raise HTTPException(404, "文档不存在")
    path.unlink()
    await _delete_knowledge_index(project_id, filename)
    return {"status": "ok"}


# ==================== 全文搜索（实现函数，被前面的路由调用）====================

async def _do_search_knowledge(q: str, project_id: Optional[str], limit: int):
    if not q.strip():
        raise HTTPException(400, "查询不能为空")
    try:
        rows = await knowledge_catalog.search(db, q, project_id, limit)
    except knowledge_catalog.CatalogSearchError as exc:
        raise HTTPException(500, f"搜索失败: {exc}") from exc
    return {"query": q, "results": [dict(r) for r in rows], "count": len(rows)}


# ==================== 扫描路径配置（PUT，其余 GET 已在前面定义）====================

class ScanPathsBody(BaseModel):
    scan_paths: List[dict]


@router.put("/projects/{project_id}/scan-paths")
async def update_scan_paths(project_id: str, body: ScanPathsBody):
    """更新项目知识库扫描路径配置"""
    if not await project_repo.update_knowledge_scan_config(db, project_id, body.scan_paths):
        raise HTTPException(404, "项目不存在")
    return {"status": "ok", "scan_paths": body.scan_paths}


@router.post("/projects/{project_id}/sync-from-repo")
async def sync_from_repo(project_id: str):
    root, paths = await _scan_source(project_id)
    destination = await asyncio.to_thread(_get_docs_dir, project_id)
    return await knowledge_sync.sync(root, paths, destination, project_id, _upsert_knowledge_index)
