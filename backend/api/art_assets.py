"""美术资产库 API"""
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from typing import Optional
from database import db
from repositories import art_assets as catalog

router = APIRouter(prefix="/api/art-assets", tags=["art-assets"])


@router.get("")
async def search_art_assets(
    q: Optional[str] = Query(None, description="关键词"),
    type: Optional[str] = Query(None, description="类型: icon/illustration/photo/sprite"),
    style: Optional[str] = Query(None, description="风格: flat/outline/filled"),
    source: Optional[str] = Query(None, description="来源: iconify/kenney/pexels"),
    format: Optional[str] = Query(None, description="格式: svg/png/jpg"),
    limit: int = Query(20, le=100),
    offset: int = Query(0),
):
    """搜索美术资产库"""
    return await catalog.search(db, keyword=q, kind=type, style=style, source=source, fmt=format, limit=limit, offset=offset)


@router.get("/stats")
async def art_assets_stats():
    """资产库统计"""
    return await catalog.stats(db)


@router.get("/ue-imported")
async def get_ue_imported_assets(ue_path_prefix: str = "/Game/", limit: int = 50):
    """静态集合路径须先于下方的资产 ID 路由注册。"""
    assets = await catalog.ue_imports(db, ue_path_prefix, limit)
    return {"assets": assets, "total": len(assets)}


@router.get("/{asset_id}")
async def get_art_asset(asset_id: str):
    row = await catalog.get(db, asset_id)
    if row is None:
        raise HTTPException(404, "资产不存在")
    return row


@router.post("/{asset_id}/use")
async def mark_asset_used(asset_id: str):
    await catalog.mark_used(db, asset_id)
    return {"ok": True}


class SearchWebRequest(BaseModel):
    query: str
    asset_type: str = "photo"   # photo / illustration / texture
    limit: int = 5


@router.post("/search-web")
async def search_web_and_store(req: SearchWebRequest):
    """从网络搜索资产并入库（Pexels / unDraw / Poly Haven）"""
    from art_asset_searcher import search_and_store
    ids = await search_and_store(req.query, req.asset_type, req.limit)
    return {"stored": len(ids), "asset_ids": ids,
            "message": f"已入库 {len(ids)} 条资产" if ids else "未找到匹配资产（检查 API Key 配置）"}


@router.patch("/{asset_id}/ue-path")
async def update_asset_ue_path(asset_id: str, body: dict):
    """手动更新或清除资产的 UE 内部路径（用于修正错误导入记录）"""
    ue_path = body.get("ue_path", "")
    if not await catalog.set_ue_path(db, asset_id, ue_path):
        raise HTTPException(404, "资产不存在")
    return {"ok": True, "asset_id": asset_id, "ue_path": ue_path}
