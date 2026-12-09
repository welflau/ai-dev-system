"""
Plugin 只读 API —— 暴露各 AgentClient 已安装的插件给「套件与插件」页

Plugin 和 ConfigPack 是同类东西（都是内容容器），但作用域不同：
ConfigPack 是项目级、ADS 可装可卸；Plugin 是机器级、ADS 只读。所以这个
router 不挂在 /api/projects/{id} 下 —— 插件跟看哪个项目无关。

端点：
- GET /api/plugins              列表（默认只给已安装的，?all=true 带上市场里可浏览的）
- GET /api/plugins/detail       单个插件的内容明细（skills/commands/agents/rules/hooks/mcp）
- GET /api/plugins/ads          ADS 自己的成套插件（backend/plugins/）
- GET /api/plugins/ads/detail   单个 ADS 套件的 Action / skill 明细

**只读**：没有 install / enable 端点，也永远不会有。插件的开关记在各 Client
自己的 settings.json 里，ADS 去改它等于替用户操作别人的客户端配置。
"""
import database
import json
import logging
from repositories import projects as project_repo
from pathlib import Path
from typing import Any, Dict, List

from fastapi import APIRouter, HTTPException

from plugin_scanner import scan_plugins, iter_skill_files, _CONTENT_DIRS
from plugins.registry import get_ads_plugin, list_ads_plugins

router = APIRouter(prefix="/api/plugins", tags=["plugins"])
logger = logging.getLogger("api.plugins")

from services import plugin_catalog
from services.plugin_catalog import _CLI_LABELS, _list_md


@router.get("")
async def list_plugins(all: bool = False, cli: str = ""):
    """列出插件，按 Client → marketplace 分组。

    Args:
        all: 默认 False，只返回 enabledPlugins 里登记过的（本机 23 个）。
             True 则带上 marketplace 里可浏览但用户没装的（本机 344 个）——
             marketplace 是整仓克隆，那几百个目录不是用户的选择，默认不展示。
        cli: 只看某个 Client（workbuddy / codebuddy / claude）。
    """
    try:
        plugins = scan_plugins()
    except Exception as e:
        logger.warning("扫描 Plugin 失败: %s", e)
        raise HTTPException(500, f"扫描插件失败: {e}")

    return plugin_catalog.group_plugins(plugins, all, cli)


async def _project_traits(project_id: str):
    if not project_id:
        return None
    row = await project_repo.find_trait_column(database.db, project_id)
    if not row:
        return []
    raw = row["traits"] if isinstance(row, dict) else row[0]
    return [str(t) for t in project_repo.trait_array(raw)]


@router.get("/ads")
async def list_ads_suite_plugins(project_id: str = ""):
    """ADS 进程内的成套插件。可选 project_id 用来标当前项目会不会启用。"""
    traits = await _project_traits(project_id)
    plugins = list_ads_plugins(traits=traits)
    return {
        "plugins": plugins,
        "counts": {
            "shown": len(plugins),
            "active": sum(1 for p in plugins if p.get("active")),
        },
        "project_id": project_id or None,
        "traits": traits,
    }


@router.get("/ads/detail")
async def ads_suite_plugin_detail(id: str, project_id: str = ""):
    traits = await _project_traits(project_id)
    info = get_ads_plugin(id, traits=traits)
    if not info:
        raise HTTPException(404, f"ADS 套件不存在: {id}")
    info["project_id"] = project_id or None
    info["traits"] = traits
    return info




@router.get("/detail")
async def plugin_detail(key: str, cli: str = ""):
    """单个插件的内容明细。

    Args:
        key: "<plugin>@<marketplace>"，即 scan_plugins 返回的 key。
        cli: 同名插件可能装在多个 Client 里（sheetagent 在 WorkBuddy 和
             CodeBuddy 各有一份），给了就精确到一个。
    """
    match = None
    for p in scan_plugins():
        if p["key"] != key:
            continue
        if cli and p["cli"] != cli:
            continue
        match = p
        break
    if not match:
        raise HTTPException(404, f"插件不存在: {key}")

    return plugin_catalog.contents(match)
