"""浏览器页面入口：深链接始终返回同一份首页，图标独立提供。"""
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from config import settings
from services.frontend_assets import versioned_index

router = APIRouter()
frontend_dir = Path(settings.FRONTEND_DIR)
INDEX_MISSING = "前端文件未找到，请确保 frontend/ 目录存在"
INDEX_ERRORS = {404: {
    "description": "找不到可用的首页文件",
    "content": {"application/json": {"example": {"message": INDEX_MISSING}}},
}}


@router.get("/app", response_class=HTMLResponse, responses=INDEX_ERRORS)
@router.get("/app/{path:path}", response_class=HTMLResponse, responses=INDEX_ERRORS)
async def serve_frontend(path: str = ""):
    """提供前端页面"""
    index_file = frontend_dir / "index.html"
    if not index_file.is_file():
        return JSONResponse({"message": INDEX_MISSING}, status_code=404)
    return FileResponse(await run_in_threadpool(versioned_index, index_file), media_type="text/html",
                        headers={"Cache-Control": "no-cache, no-store, must-revalidate"})


@router.get("/favicon.ico", include_in_schema=False)
async def favicon():
    icon = frontend_dir / "assets" / "arda-logo.ico"
    if not icon.is_file():
        return Response(status_code=404)
    return FileResponse(icon, media_type="image/x-icon")
