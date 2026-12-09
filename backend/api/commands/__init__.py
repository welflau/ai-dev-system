"""
Commands API — 斜杠命令路由

提供 /api/commands 端点，前端用 /command 前缀触发，直接执行后端操作，
无需经过 LLM 识别意图。

命令定义：backend/skills/commands/*.md（frontmatter 声明元信息）
内置命令：compact / memory / think / skills

路由：
  GET  /api/commands                  — 列出所有可用命令（用于前端补全）
  POST /api/commands/{name}           — 执行命令（全局上下文）
  POST /api/projects/{pid}/commands/{name} — 执行命令（项目上下文）
"""
import database
import json as _j
import re as _re
import asyncio
import logging
from runtime_facade import registered_agents, skill_catalog
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter
from services.commands.catalog import _BUILTIN_COMMANDS, _parse_command_md, _load_disk_commands, _load_project_commands, get_all_commands
from services.commands import CommandResult
from services.commands.usage import (
    _cmd_compact, _cmd_clear, _cmd_cost, _cmd_help, _cmd_status, _cmd_model, _cmd_doctor,
)
from services.commands.knowledge import (
    _cmd_memory, _cmd_memory_export, _cmd_memory_import, _cmd_save_to_knowledge, _cmd_search_knowledge,
)
from services.commands.workspace import (
    _cmd_ads_init, _cmd_diff, _cmd_commit, _cmd_aicr_check, _cmd_harness_audit, _cmd_mcp_config,
)
from services.commands.tasks import (
    _cmd_tasks,
)

from repositories import chat_recording, pack_records, projects as project_repo
from database import db
from ..chat import _save_chat_message  # 斜杠命令落库：复用 chat.py 的持久化工具
from .execution import register_execution
from services.commands import dispatch
from services.commands.inventory import _cmd_agents, _cmd_context, _cmd_skills, _cmd_aicr_rules
from services.commands.project_skills import _list_project_skills_as_commands, _match_project_skill
from services.commands.settings import _cmd_aicr_config, _cmd_config, _cmd_think
from services.commands.ue import _cmd_ue_run, _cmd_ue_bp_gen, _cmd_ue_level

_ADS_MCP_FILE = Path(".ads") / "mcp_servers.json"

logger = logging.getLogger("api.commands")

router = APIRouter(tags=["commands"])

# ── 路由 ──────────────────────────────────────────────────────────────────────

@router.get("/api/commands")
async def list_commands(project_id: Optional[str] = None):
    """列出所有可用命令（供前端补全）。

    project_id 不为空时，额外合并 .claude/commands/ 和 .ads/commands/ 的项目级命令。
    """
    repo_path = ""
    if project_id:
        try:
            repo_path = await project_repo.get_repo_path(database.db, project_id, missing="")
        except Exception:
            pass
    cmds = await asyncio.to_thread(get_all_commands, repo_path=repo_path)
    result = [
        {
            "name": name,
            "description": info["description"],
            "args_hint": info.get("args_hint", ""),
            "requires_project": info.get("requires_project", False),
            "source": info.get("source", "system"),
        }
        for name, info in sorted(cmds.items())
    ]
    # 合并项目本地 Skill（.ads / .Agent / .codebuddy / .claude），可用 / 触发
    if project_id:
        try:
            existing = {c["name"] for c in result}
            for sk in await _list_project_skills_as_commands(project_id):
                if sk["name"] not in existing:
                    result.append(sk)
                    existing.add(sk["name"])
        except Exception as e:
            logger.debug("合并项目 Skill 到命令列表失败: %s", e)
    return {"commands": result}


def _dispatch_at_call(*args, **kwargs):
    return _dispatch_command(*args, **kwargs)


execute_global_command, execute_project_command, execute_project_command_path = register_execution(router, _dispatch_at_call)


# ── 命令分发 ──────────────────────────────────────────────────────────────────


async def _dispatch_command(
    name: str,
    args: str = "",
    project_id: Optional[str] = None,
    context: dict = {},
) -> CommandResult:
    """命令分发器：路由到对应处理函数"""
    handlers = {
        "compact":        _cmd_compact,
        "memory":         _cmd_memory,
        "think":          _cmd_think,
        "skills":         _cmd_skills,
        "ue-run":         _cmd_ue_run,
        "ue-bp-gen":      _cmd_ue_bp_gen,
        "ue-level":       _cmd_ue_level,
        "memory-export":  _cmd_memory_export,
        "memory-import":  _cmd_memory_import,
        "ads-init":       _cmd_ads_init,
        "aicr-check":          _cmd_aicr_check,
        "aicr-config":         _cmd_aicr_config,
        "aicr-rules":          _cmd_aicr_rules,
        "save-to-knowledge":   _cmd_save_to_knowledge,
        "search-knowledge":    _cmd_search_knowledge,
        "harness-audit":       _cmd_harness_audit,
        "mcp-config":          _cmd_mcp_config,
        # ── 与 Claude Code 名称统一的命令 ──
        "doctor":    _cmd_doctor,
        "cost":      _cmd_cost,
        "review":    _cmd_aicr_check,
        "mcp":       _cmd_mcp_config,
        "init":      _cmd_ads_init,
        "diff":      _cmd_diff,
        "config":    _cmd_config,
        "commit":    _cmd_commit,
        "context":   _cmd_context,
        # ── 通用便捷命令 ──
        "help":      _cmd_help,
        "model":     _cmd_model,
        "clear":     _cmd_clear,
        "status":    _cmd_status,
        "tasks":     _cmd_tasks,
        "todos":     _cmd_tasks,   # 别名
        "agents":    _cmd_agents,
    }
    return await dispatch.execute(name, args, project_id, context, handlers=handlers,
                                  match_project_skill=_match_project_skill, save_message=_save_chat_message)
