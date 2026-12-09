"""
Agent API — 返回 Agent 实时信息（从注册中心和 Action 池动态读取）
"""
import database
from services import agent_catalog
from services.agent_catalog import _extract_prompt_preview, _CHAT_ASSISTANT_PROMPT_SUMMARY
from fastapi import APIRouter

router = APIRouter(prefix="/api/agents", tags=["agents"])


@router.get("")
async def list_agents():
    """获取所有 Agent 详情（含 Actions、Mode、Watch、Schema）"""
    from orchestrator import orchestrator
    from actions.host_operations import catalog_action

    return agent_catalog.agent_cards(orchestrator, catalog_action)


@router.get("/status")
async def get_agents_status():
    """获取所有 Agent 实时运行状态"""
    from orchestrator import orchestrator
    status = orchestrator.get_agent_status()
    agents_dict = status.get("agents", status)

    for name, agent in orchestrator.agents.items():
        if name in agents_dict:
            agents_dict[name]["actions"] = agent.list_actions()
            agents_dict[name]["react_mode"] = agent.react_mode.value if hasattr(agent.react_mode, 'value') else str(agent.react_mode)
            agents_dict[name]["watch_actions"] = list(agent.watch_actions) if agent.watch_actions else []
            agents_dict[name]["is_action_mode"] = len(agent.list_actions()) > 0

    return status


@router.get("/orchestrator")
async def get_orchestrator_status():
    """Orchestrator 调度引擎详细状态：正在处理 + 待处理队列"""
    from orchestrator import orchestrator

    return await agent_catalog.queue_snapshot(orchestrator, database.db)


@router.get("/actions")
async def list_all_actions():
    """获取 Action 池全览"""
    from actions.host_operations import catalog_descriptions
    from orchestrator import orchestrator
    agent_actions = {}
    for name, agent in orchestrator.agents.items():
        agent_actions[name] = agent.list_actions()
    return {"actions": catalog_descriptions(), "agent_actions": agent_actions}


@router.get("/{agent_name}")
async def get_agent(agent_name: str):
    """获取单个 Agent 详情"""
    from orchestrator import orchestrator
    agent = orchestrator.agents.get(agent_name)
    if not agent:
        return {"error": f"Agent '{agent_name}' not found"}

    icons = {"ProductAgent": "📝", "ArchitectAgent": "🏗️", "DevAgent": "💻",
             "TestAgent": "🧪", "ReviewAgent": "🔍", "DeployAgent": "🚀"}

    return {
        "name": agent_name,
        "icon": icons.get(agent_name, "🤖"),
        "agent_type": agent.agent_type,
        "react_mode": agent.react_mode.value if hasattr(agent.react_mode, 'value') else "single",
        "actions": agent.list_actions(),
        "watch_actions": list(agent.watch_actions) if agent.watch_actions else [],
    }
