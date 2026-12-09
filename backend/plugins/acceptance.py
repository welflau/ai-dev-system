"""选择并执行插件的产品验收扩展，项目可在上下文中直接提供 traits。"""
import importlib
import logging
from typing import Any, Dict, Optional

import database
from actions.base import _match_traits
from plugins.registry import _read_plugin_manifest, iter_plugin_dirs
from repositories import projects as project_repo

logger = logging.getLogger("plugins.acceptance")


async def build_plugin_acceptance_evidence(
    context: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """根据项目 `project_traits` 查找激活插件的 `acceptance.py`，调用
    `build_acceptance_evidence(context)` 派生领域专属的验收证据包与验收准则。"""
    traits = set(context.get("project_traits") or [])
    if not traits and context.get("project_id"):
        try:
            proj = await project_repo.find_trait_column(database.db, context["project_id"])
            raw_t = (proj or {}).get("traits")
            if isinstance(raw_t, str) and raw_t.strip():
                traits = set(project_repo.decode_trait_json(raw_t))
            elif isinstance(raw_t, list):
                traits = set(raw_t)
        except Exception as exc:
            logger.debug("无法读取验收用项目 traits: %s", exc)

    for plugin_dir in iter_plugin_dirs():
        acc_file = plugin_dir / "acceptance.py"
        if not acc_file.is_file():
            continue
        p_info = _read_plugin_manifest(plugin_dir)
        # 若声明了 required_traits 且当前项目 traits 不匹配，则跳过
        if traits and not _match_traits(p_info.get("required_traits"), traits):
            continue
        mod_name = f"plugins.{plugin_dir.name}.acceptance"
        try:
            mod = importlib.import_module(mod_name)
            fn = getattr(mod, "build_acceptance_evidence", None)
            if callable(fn):
                res = await fn(context)
                if isinstance(res, dict) and res:
                    logger.info("🔌 插件 %s 已注入专属产品验收证据包", plugin_dir.name)
                    return res
        except Exception as e:
            logger.warning("加载/执行插件验收模块失败 %s: %s", mod_name, e)
    return None
