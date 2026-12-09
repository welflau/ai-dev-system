"""图片生成 API — LightAI 图片请求管理"""
import config
from services import lightai_refresh
import json
import sys
from pathlib import Path
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from typing import Optional
from database import db
from repositories import image_requests
from utils import now_iso
from config import settings

router = APIRouter(prefix="/api/image-gen", tags=["image-gen"])


class ImageRequest(BaseModel):
    prompt: str = Field(..., description="生图描述")
    project_id: str = Field(default="", description="所属项目 ID")
    ticket_id: str = Field(default="", description="所属工单 ID")
    requester: str = Field(default="manual", description="请求方")
    engine: str = Field(default="", description="引擎：gemini/gemini2/jimeng/midjourney")
    aspect_ratio: str = Field(default="1:1")
    image_size: str = Field(default="2K")
    callback_doc: str = Field(default="", description="文档路径（用于替换占位符）")


@router.post("")
async def create_image_request(req: ImageRequest):
    """提交图片生成请求"""
    from image_processor import request_image
    tag = await request_image(
        prompt=req.prompt,
        project_id=req.project_id,
        ticket_id=req.ticket_id,
        requester=req.requester,
        engine=req.engine,
        aspect_ratio=req.aspect_ratio,
        image_size=req.image_size,
        callback_doc=req.callback_doc,
    )
    return {"tag": tag, "message": "图片请求已入队"}


@router.get("")
async def list_image_requests(project_id: str = "", limit: int = 20):
    """查询图片请求列表"""
    rows = await image_requests.recent(db, project_id, limit)
    return {"requests": [dict(r) for r in rows]}


@router.get("/{req_id}")
async def get_image_request(req_id: str):
    """查询单个图片请求状态"""
    row = await image_requests.get(db, req_id)
    if not row:
        raise HTTPException(404, "请求不存在")
    return dict(row)


@router.get("/config/status")
async def get_lightai_config_status():
    """返回 LightAI 配置状态（前端 AI 配置面板使用）"""
    has_key = bool(settings.LIGHTAI_API_KEY)
    return {
        "configured": has_key,
        "api_base": settings.LIGHTAI_API_BASE,
        "engine": settings.LIGHTAI_IMAGE_ENGINE,
        "timeout": settings.LIGHTAI_IMAGE_TIMEOUT,
        "engines": ["gemini", "gemini2", "jimeng", "midjourney"],
    }


class TestLightAIRequest(BaseModel):
    api_key: Optional[str] = None
    api_base: Optional[str] = None


@router.post("/config/test")
async def test_lightai_connection(body: TestLightAIRequest = None):
    """测试 LightAI API 连接；优先使用请求体中的 Key（未保存也能测试）"""
    from services.lightai_connection import check
    return await check(body.api_key if body else None, body.api_base if body else None, store=db)


@router.get("/config/refresh-key/urls")
async def get_lightai_community_urls():
    """读取 refresh_key.py 已配置的社区 URL 列表"""
    for base in [".codebuddy", ".workbuddy", ".claude"]:
        env_json = Path.home() / base / "skills" / "lightai-skill" / "scripts" / "env.json"
        if env_json.exists():
            try:
                data = json.loads(env_json.read_text(encoding="utf-8"))
                urls = data.get("SKILL_COMMUNITY_URLS", [])
                if isinstance(urls, str):
                    urls = [urls] if urls else []
                old = data.get("SKILL_COMMUNITY_URL", "")
                if old and old not in urls:
                    urls.append(old)
                return {"urls": urls}
            except (OSError, ValueError, TypeError, AttributeError):
                pass
    return {"urls": []}


@router.post("/config/refresh-key")
async def refresh_lightai_key(body: dict = {}):
    """执行 refresh_key.py 自动刷新 LightAI API Key，SSE 流式输出日志"""
    community_url = (body or {}).get("community_url", "").strip()

    helper = lightai_refresh.locate(Path.home())
    return StreamingResponse(
        lightai_refresh.stream(helper, community_url, settings, config.BASE_DIR), media_type="text/event-stream",
    )
