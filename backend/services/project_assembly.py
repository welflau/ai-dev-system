"""只读预览 SOP、成员、技能和连接状态；生成建议不改变装配。"""
import logging

from project_traits import matches
from mcp_client import mcp_client
from runtime_facade import get_orchestrator, skill_catalog
from sop import loader as sop

logger = logging.getLogger(__name__)


def _agents(registry, traits):
    active, excluded = [], []
    for name, agent in registry.items():
        cfg = getattr(type(agent), "available_for_traits", None)
        if matches(cfg, traits):
            active.append(name)
        else:
            excluded.append({"agent": name, "reason": f"available_for_traits={cfg} 跟项目 traits 不匹配"})
    return active, excluded


def _skills(catalog, agents, traits):
    by_agent = {}
    for name in agents:
        by_agent[name] = [
            {"id": sid, "name": info.get("name", sid), "priority": info.get("priority", "medium"),
             "matched": info.get("traits_match") or {}}
            for sid in catalog.get_skills_for_agent(name, traits=traits)
            if isinstance(info := catalog.skills.get(sid), dict)]
    return by_agent


def _rules(catalog, traits):
    return [{"id": rid, "description": info.get("description", ""), "alwaysApply": info.get("alwaysApply", False)}
            for rid in catalog.get_rules_for_context(traits=traits) if isinstance(info := catalog.rules.get(rid), dict)]


def _servers(traits):
    try:
        servers = mcp_client.get_status().get("servers") or {}
        return [{"name": name, "enabled": info.get("enabled", False), "status": info.get("status"),
                 "applicable_to_traits": matches(info.get("enabled_for_traits"), traits),
                 "tools_count": len(info.get("tools") or [])}
                for name, info in servers.items() if isinstance(info, dict)]
    except Exception:
        logger.warning("预览无法读取 MCP 状态", exc_info=True)
        return []


def _advice(traits, has_stages):
    # 5. Warnings —— 缺必填维度 / 冲突
    warnings = []
    has_platform = any(t.startswith("platform:") for t in traits)
    has_category = any(t.startswith("category:") for t in traits)
    is_video = "category:video" in traits or "pipeline:video" in traits
    if not has_platform and not is_video:
        warnings.append("缺 platform:* trait（推荐至少有一个）")
    if not has_category:
        warnings.append("缺 category:* trait（决定主流程方向）")
    has_game = "category:game" in traits
    has_engine = any(t.startswith("engine:") for t in traits)
    if has_game and not has_engine:
        warnings.append("category:game 但缺 engine:*（ue5/godot4/unity/none），SOP 会缺引擎编译阶段")
    if "category:video" in traits and "pipeline:video" not in traits:
        warnings.append("category:video 但缺 pipeline:video，会装配文章 demo 链或内容/设计插件")

    if not has_stages:
        warnings.append("SOP 为空，无可执行阶段")

    # 6. Suggestions —— 基于 traits 推下一步能加什么
    suggestions = []
    if has_game and "multiplayer:true" not in traits and has_engine:
        suggestions.append({
            "hint": "如果项目涉及多人对战，可加 multiplayer:true，SOP 会自动插入多人压测阶段",
            "trait": "multiplayer:true",
        })
    if "platform:web" in traits and "i18n" not in traits:
        suggestions.append({
            "hint": "若需国际化，可加 i18n，SOP 会自动插入 i18n_check 阶段",
            "trait": "i18n",
        })
    if "category:video" in traits and "pipeline:video" not in traits:
        suggestions.append({
            "hint": "视频项目应加 pipeline:video，才会启用 Director 制片链",
            "trait": "pipeline:video",
        })

    return warnings, suggestions


def preview(traits, ticket_type, include_rules):
    flow = sop.compose_sop(traits=traits, ticket_type=ticket_type)
    fields = ("id", "name", "agent", "action", "trigger_on", "success_status", "description")
    stages = [{key: stage.get(key) for key in fields} for stage in flow.get("stages", [])]
    active, excluded = _agents(get_orchestrator().agents, set(traits))
    catalog = skill_catalog()
    warnings, suggestions = _advice(traits, bool(stages))
    return {"traits": traits, "ticket_type": ticket_type, "effective_config": {
        "sop": {"stages": stages, "fragments_activated": flow.get("composed_from_fragments") or []},
        "agents": {"active": active, "excluded": excluded}, "skills_by_agent": _skills(catalog, active, traits),
        "rules": _rules(catalog, traits) if include_rules else [], "mcps": _servers(set(traits))},
        "warnings": warnings, "suggestions": suggestions}
