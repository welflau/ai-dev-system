"""按项目列出实际生效的 Agent、技能、命令、MCP、规则和钩子。"""
import logging
from services import project_mcp_inventory
import asyncio
from services import project_skill_inventory, project_hook_inventory, project_rule_inventory
from services import project_agent_inventory, project_command_inventory
from runtime_facade import get_orchestrator, skill_catalog
from fastapi import HTTPException
from repositories import projects as project_repo
from repositories import pack_records

logger = logging.getLogger("api.projects")


def register(router, *, pack_manager, get_store):
    @router.get("/{project_id}/agents/all")
    async def get_project_agents_all(project_id: str):
        """读取已注册的 Agent；项目、套件和插件文件在工作线程扫描。"""
        project = await project_repo.get_project(get_store(), project_id)
        if not project:
            raise HTTPException(404, "项目不存在")
        root = project.get("git_repo_path")
        installed = await pack_records.project_names(get_store(), project_id) if root else []
        builtin = project_agent_inventory.builtins(getattr(get_orchestrator(), "agents", {}))
        return await asyncio.to_thread(project_agent_inventory.inventory, builtin, root, installed, pack_manager().root)

    @router.get("/{project_id}/skills/all")
    async def get_project_skills_all(project_id: str):
        """按来源和 CLI 返回技能清单；只有项目配置查询在事件循环中执行。"""
        skill_loader = skill_catalog()
        workspace = await project_repo.workspace_paths(get_store(), project_id)
        installed = await pack_records.project_names(get_store(), project_id)
        return await asyncio.to_thread(project_skill_inventory.inventory, workspace, installed, skill_loader, pack_manager().root)

    @router.get("/{project_id}/commands/all")
    async def get_project_commands_all(project_id: str):
        """命令的来源、描述与预览正文来自同一个定义。"""
        root = await project_repo.get_repo_path(get_store(), project_id, missing="")
        installed = await pack_records.project_names(get_store(), project_id) if root else []
        return await asyncio.to_thread(project_command_inventory.inventory, root, installed, pack_manager().root)

    @router.get("/{project_id}/mcp/all")
    async def get_project_mcp_all(project_id: str):
        """合并三来源 MCP：内置(全局 mcp_servers.json) / 用户(settings.json mcpServers) / Pack。"""

        repo_path = await project_repo.get_repo_path(get_store(), project_id, missing="")

        return await project_mcp_inventory.inventory(
            repo_path, pack_manager, lambda: pack_records.project_names(get_store(), project_id),
        )

    @router.post("/{project_id}/mcp/warmup")
    async def warmup_project_mcp(project_id: str):
        """项目打开时预热 MCP server：后台 fire-and-forget，立即返回。

        前端在 showProjectDetail 时调用，让 MCP server 在用户开始对话前完成初始化。
        """
        try:
            repo_path = await project_repo.get_repo_path(get_store(), project_id, missing="")
            if repo_path:
                from mcp_client import mcp_client
                asyncio.create_task(mcp_client.warmup_project_servers(repo_path))
        except Exception as e:
            logger.debug("MCP warmup error (ignored): %s", e)
        return {"ok": True}

    @router.get("/{project_id}/rules/all")
    async def get_project_rules_all(project_id: str):
        """按来源和 CLI 列出项目的规则。"""
        repo = await project_repo.get_repo_path(get_store(), project_id, missing="")
        installed = await pack_records.project_names(get_store(), project_id)
        return await asyncio.to_thread(project_rule_inventory.inventory, repo, installed, pack_manager().root)

    @router.get("/{project_id}/hooks/all")
    async def get_project_hooks_all(project_id: str):
        """按来源和 CLI 列出项目的钩子。"""
        workspace = await project_repo.workspace_paths(get_store(), project_id)
        installed = await pack_records.project_names(get_store(), project_id)
        return await asyncio.to_thread(project_hook_inventory.inventory, workspace, installed, pack_manager().root)

    return (
        get_project_agents_all,
        get_project_skills_all,
        get_project_commands_all,
        get_project_mcp_all,
        warmup_project_mcp,
        get_project_rules_all,
        get_project_hooks_all,
    )
