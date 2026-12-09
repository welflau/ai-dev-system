"""
系统全局设置 API

GET  /api/system/settings          — 读取所有设置
POST /api/system/settings          — 批量更新设置（只更新提交的 key）
GET  /api/system/settings/{key}    — 读取单个值
"""
from fastapi import APIRouter
from pydantic import BaseModel
from typing import Dict

from database import db
from repositories import system_settings
from repositories.system_settings import DEFAULTS as _DEFAULTS

router = APIRouter(prefix="/api/system", tags=["system"])

async def get_setting(key: str) -> str:
    return await system_settings.get(db, key)


async def get_all_settings() -> Dict[str, str]:
    return await system_settings.all_values(db)


@router.get("/settings")
async def read_all_settings():
    return {"settings": await get_all_settings()}


@router.get("/settings/{key}")
async def read_setting(key: str):
    value = await get_setting(key)
    return {"key": key, "value": value}


class SettingsUpdate(BaseModel):
    settings: Dict[str, str]


@router.post("/settings")
async def update_settings(body: SettingsUpdate):
    return {"updated": await system_settings.save(db, body.settings)}
