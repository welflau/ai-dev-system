"""
ChatAssistantAgent — AI 助手对话 Agent（P2 引入，双轨运行阶段）

继承 BaseAgent，但不走标准 execute(task_name, context) 入口，
新增 chat() 作为对话专用入口，返回 {"reply": ..., "action": ...} 对齐 ChatResponse。

与旧 chat.py 路径的区别：
- 用 llm_client.chat_with_tools（Anthropic 原生 tool_use）替代 [ACTION:XXX] 文本协议
- 能力来源：self._actions + 每个 Action 的 tool_schema（LLM 看得到的工具集）
- create_requirement 不暴露给 LLM —— LLM 只能调 confirm_requirement 产草稿

feature flag: settings.CHAT_USE_AGENT 控制双轨
"""
from llm.calls import model_call_scope
import config
import database
import events
import json as _json
import os
from contextlib import aclosing
from functools import partial

from agents.chat_stream_events import stream_events
from database import db
from repositories import chat_resume
from project_traits import parse_traits
from runtime_facade import create_query_budget, create_query_loop
from llm.public_config import model_config
import json
import logging
import re
from typing import Any, Dict, List, Optional

from llm.protocol import _model_supports_thinking
from agents.chat_prompts import _build_manual_mode_section, _infer_rules_scene, global_prompt, project_prompt
from agents.base import BaseAgent, ReactMode
from actions.chat.confirm_requirement import ConfirmRequirementAction, ConfirmRequirementsBatchAction
from actions.chat.confirm_bug import ConfirmBugAction
from actions.chat.confirm_project import ConfirmProjectAction
from actions.chat.open_project import OpenProjectAction
from actions.chat.create_requirement import CreateRequirementAction
from actions.chat.pause_requirement import PauseRequirementAction, PauseRequirementsBatchAction
from actions.chat.resume_requirement import ResumeRequirementAction
from actions.chat.close_requirement import CloseRequirementAction
from actions.chat.generate_document import GenerateDocumentAction
from actions.chat.git_log import GitLogAction
from actions.chat.git_list_branches import GitListBranchesAction
from actions.chat.git_switch_branch import GitSwitchBranchAction
from actions.chat.git_read_file import GitReadFileAction
from actions.chat.git_merge import GitMergeAction
from actions.chat.get_requirement_pipeline import GetRequirementPipelineAction
from actions.chat.get_ticket_status import GetTicketStatusAction
from actions.chat.get_requirement_logs import GetRequirementLogsAction
from actions.chat.get_build_logs import GetBuildLogsAction
from actions.chat.get_bugs import GetBugsAction                            # K P1
from actions.chat.get_ci_builds import GetCIBuildsAction                   # K P1
from actions.chat.get_failure_cases import GetFailureCasesAction           # K P1
from actions.chat.get_milestones import GetMilestonesAction                # K P2
from actions.chat.search_knowledge import SearchKnowledgeAction        # 知识库全文搜索
from actions.chat.search_ticket_history import SearchTicketHistoryAction  # 历史工单检索
from actions.chat.fetch_url import FetchUrlAction                         # 访问外部 URL
from actions.chat.confirm_save_doc import ConfirmSaveDocAction            # 保存对话内容为项目文档
from actions.chat.load_skill import LoadSkillAction                        # v0.20 主动触发 Skill
from actions.chat.get_memory import GetMemoryAction                       # 查询 Agent Memory
from actions.chat.competitor_analysis import CompetitorAnalysisAction     # 竞品反拆
from actions.chat.read_local_file import ReadLocalFileAction               # 读本地文件（Skill 文档等）
from actions.chat.install_project_skill import InstallProjectSkillAction   # 项目 Skill 安装/卸载
from actions.chat.install_local_skill import InstallLocalSkillAction        # 本地目录装成 Skill
from actions.chat.browse_marketplace import BrowseMarketplaceAction        # 浏览/安装/卸载市场 Skill
from actions.chat.glob_search import GlobAction, GrepAction, ListDirectoryAction  # 文件系统搜索
from actions.chat.web_search import WebSearchAction                        # 联网搜索
from actions.chat.shell_exec import ShellAction                            # Shell 执行
from actions.chat.memory_write import MemoryWriteAction                    # 写入记忆
from actions.chat.read_many_files import ReadManyFilesAction               # 批量读文件
from actions.chat.dispatch_subtask import DispatchSubtaskAction, DispatchParallelSubtasksAction  # 子任务派发（L8）
from actions.chat.manage_skill import ManageSkillAction                    # Skill 开关管理
from actions.chat.set_session_flag import SetSessionFlagAction, get_session_flag  # L9 Feature Flags
from actions.chat.create_github_repo import CreateGithubRepoAction         # GitHub 建仓库
from actions.chat.confirm_skill import ConfirmSkillAction                  # TODO H：Skill 草案确认
from actions.chat.generate_video import GenerateVideoAction                # 即时生视频（确认卡 → 后台生成）
from chat_tool_labels import TOOL_LABELS as _TOOL_LABELS_PY
from plugins.registry import require_action_class

logger = logging.getLogger("agent.chat_assistant")


async def _maybe_autoaicr(tool_done_event, project: dict) -> dict | None:
    """在 write/edit 工具完成后尝试触发 AutoAICR，返回 aicr_feedback SSE 事件或 None。"""
    try:
        diff = tool_done_event.result or ""
        if not diff or len(diff) < 20:
            return None
        from aicr import aicr_engine
        project_id = project.get("id") if project else None
        traits = []
        if project:
            traits = parse_traits(project.get("traits"))
        result = await aicr_engine.run_autoaicr(
            diff=diff[:6000],
            file_paths=[tool_done_event.args_hint or ""],
            project_traits=traits,
            project_id=project_id,
        )
        if not result.has_issues and not result.suggestions:
            return None
        return {
            "type": "aicr_feedback",
            "scene": result.scene.value,
            "issues": [{"rule": i.rule, "message": i.message, "severity": i.severity}
                       for i in result.issues],
            "suggestions": [{"rule": s.rule, "message": s.message, "severity": s.severity}
                            for s in result.suggestions],
            "passed": result.passed,
        }
    except Exception as e:
        logger.debug("AutoAICR 触发失败（忽略）: %s", e)
        return None


def _resolve_thinking_enabled(session_id: str, model_id: str) -> bool:
    """A-2: 三態 thinking 解析
    - thinking_mode=adaptive → 模型支持才開啟（默認）
    - thinking_mode=on       → 強制開啟（模型不支持時降級）
    - thinking_mode=off      → 強制關閉
    """
    mode = (get_session_flag(session_id, "thinking_mode") or "adaptive").lower()
    if mode == "off":
        return False
    if mode == "on":
        return True   # 強制開啟，不判斷模型支持
    # adaptive（默認）
    return _model_supports_thinking(model_id)


def _with_persona(prompt, agent_override):
    if not agent_override:
        return prompt
    from runtime_facade import chat_api
    persona = chat_api()._AGENT_CONFIG.get(agent_override, {}).get("persona", "")
    if not persona:
        return prompt
    return (f"{persona}\n\n[重要] 你处于 @mention 对话模式，专注回答问题和提供建议。"
            f"不要主动创建需求、工单、项目等写操作，除非用户明确要求。\n\n---\n\n{prompt}")


async def _stream_engine(agent, client, executor, project_id, session_id):
    from hooks.registry import hook_registry
    sid = session_id or "default"
    view = model_config(client)
    budget = create_query_budget(
        max_tokens=get_session_flag(sid, "budget_tokens") or config.settings.CHAT_MAX_TOKENS,
        max_turns=get_session_flag(sid, "max_turns") or config.settings.CHAT_MAX_TURNS,
        max_seconds=config.settings.CHAT_MAX_SECONDS,
    )
    factory = partial(create_query_loop, llm_client=client, tool_executor=executor, budget=budget,
                      hooks=hook_registry, max_rounds=agent.max_react_loop,
                      enable_thinking=_resolve_thinking_enabled(sid, view.model),
                      thinking_budget=max(1024, get_session_flag(sid, "thinking_budget") or 8000))
    resume = await chat_resume.read(db, project_id, session_id) if view.api_format == "cli" else ""
    return factory, resume


async def _ticket_checkpoint(context, ticket_id):
    if not ticket_id:
        return None
    from capability_check import _get_repo_path
    from checkpoint import push_checkpoint_context
    try:
        repo = await _get_repo_path(context["project_id"]) or ""
    except Exception:
        logger.debug("无法读取工单仓库路径", exc_info=True)
        repo = ""
    context["repo_path"] = repo
    return push_checkpoint_context(project_id=context["project_id"], ticket_id=ticket_id,
                                   agent_type=context["agent_type"], action="chat_stream", repo_path=repo)


# 不对 LLM 暴露为 tool 的 Action 名（只能由后端内部调用）
_INTERNAL_ONLY_ACTIONS = {"create_requirement"}


# 全局聊天下额外可用（仅在全局模式有意义）
_GLOBAL_ONLY_TOOLS = {"confirm_project", "open_project"}

# 需要 project_id 才能运行、全局模式下无意义的工具（即使暴露也会报错，直接隐藏）
_PROJECT_ONLY_TOOLS = {
    "confirm_requirement", "confirm_requirements_batch", "confirm_bug",
    "close_requirement", "pause_requirement", "resume_requirement",
    "get_requirement_pipeline", "get_ticket_status", "get_requirement_logs",
    "get_build_logs", "generate_document", "confirm_save_doc",
    "git_log", "git_read_file", "git_list_branches",
    "git_switch_branch", "git_merge",
    "dispatch_subtask", "dispatch_parallel_subtasks",
    "competitor_analysis",
}

# _CROSS_SCOPE_TOOLS 保留用于向后兼容，全局模式现在直接用"全量 - PROJECT_ONLY"
_CROSS_SCOPE_TOOLS = set()  # 不再需要，逻辑移入 _exposed_tool_schemas

# MCP 写文件工具名称集合
_MCP_WRITE_TOOLS = {
    "mcp__filesystem__write_file",
    "mcp__filesystem__edit_file",
    "mcp__filesystem__create_directory",
}


async def _ensure_writable_for_mcp(tool_name: str, tool_input: dict, project_id: str):
    """MCP 写文件工具执行前，检查 VCS 状态，P4 路径自动 checkout"""
    write_tools = {"write_file", "edit_file", "create_file"}
    short = tool_name.split("__")[-1] if "__" in tool_name else tool_name
    if short not in write_tools and tool_name not in _MCP_WRITE_TOOLS:
        return

    file_path = (tool_input or {}).get("path") or (tool_input or {}).get("file_path") or ""
    if not file_path:
        return

    abs_path = os.path.abspath(file_path)
    try:
        project = await database.db.fetch_one("SELECT mode FROM projects WHERE id = ?", (project_id,))
        if not project or project.get("mode") != "manual":
            return

        from vcs_detector import ensure_writable
        result = await ensure_writable(abs_path)
        if result.get("action") == "p4_edit":
            logger.info("🔓 P4 checkout: %s → %s", abs_path, result.get("message", ""))
        elif not result.get("ok"):
            logger.warning("⚠️ 写文件 VCS 检查: %s → %s", abs_path, result.get("message", ""))
    except Exception as e:
        logger.debug("_ensure_writable_for_mcp 失败（忽略）: %s", e)


def _record_file_change(tool_name: str, tool_input: dict, changes: list[str]):
    """记录写文件操作到 session 变更列表"""
    write_tools = {"write_file", "edit_file", "create_file"}
    short = tool_name.split("__")[-1] if "__" in tool_name else tool_name
    if short not in write_tools and tool_name not in _MCP_WRITE_TOOLS:
        return
    file_path = (tool_input or {}).get("path") or (tool_input or {}).get("file_path") or ""
    if not file_path:
        return
    if file_path not in changes:
        changes.append(file_path)


class _ChatToolExecutor:
    """
    负责：
    1. 往 Action 的 context 里注入 project_id（LLM 看不到的环境变量）
    2. 跟踪"最值得展示"的 Action 执行结果 → 用于填充 ChatResponse.action

    关于 primary_action_result 的优先级：
    当 LLM 在一轮里链式调多个工具时（如 close + confirm_requirement），
    前端只能展示一个 action 卡片。需要把最重要的那个留下：
      Tier 1（需用户交互）: confirm_requirement / confirm_bug
      Tier 2（产出物展示）: document_generated / requirement_pipeline / ticket_status / requirement_logs
      Tier 3（状态变更回执）: requirement_closed / requirement_paused / requirement_resumed / requirement_created
      Tier 4（查询结果）: git_result / error
    数字越小优先级越高；同级取最后一次调用（因为更接近"最终状态"）。
    """

    _TYPE_PRIORITY = {
        # Tier 1 — 需要用户点击确认，必须让前端渲染
        "confirm_requirement": 1,
        "confirm_requirements_batch": 1,
        "confirm_bug": 1,
        "confirm_project": 1,
        "generate_video": 1,          # 即时生视频：确认卡必须让前端渲染
        "propose_ue_framework": 1,   # v0.18 A.6
        # Tier 2 — 重要产出物 / 诊断视图
        "document_generated": 2,
        "requirement_pipeline": 2,
        "ticket_status": 2,
        "requirement_logs": 2,
        "build_logs": 2,               # v0.19.x — 构建/编译日志诊断
        # Tier 3 — 状态变更的回执
        "requirement_closed": 3,
        "requirement_paused": 3,
        "requirement_resumed": 3,
        "requirement_created": 3,
        "project_created": 3,
        # Tier 4 — 普通查询结果
        "git_result": 4,
        "error": 5,
    }

    # 需要收集全量结果的类型（用户需要逐条确认）
    _COLLECT_ALL_TYPES = {"confirm_requirement", "confirm_requirements_batch", "confirm_bug"}

    def __init__(
        self,
        agent: "ChatAssistantAgent",
        project_id: Optional[str] = None,
        session_id: Optional[str] = None,
        project_traits: Optional[List[str]] = None,
    ):
        """project_id=None 表示全局聊天场景（项目列表页），此时 ctx 里不注入 project_id"""
        self.agent = agent
        self.project_id = project_id
        self.session_id = session_id   # 全局聊天思考日志 SSE session
        self.project_traits = [str(t) for t in (project_traits or []) if str(t).strip()]
        self.changed_files: list[str] = []  # 每轮独立，互不消费其他对话的文件清单
        self.primary_action_result: Optional[Dict[str, Any]] = None
        self._primary_tier: int = 99  # 越小越优先
        # 批量收集：confirm_requirement / confirm_bug 每次调用都保留，供前端渲染多张卡片
        self.all_confirm_results: List[Dict[str, Any]] = []
        # 思考步骤：done 阶段的步骤列表，保存到 DB 后刷新可恢复
        self.thinking_steps: List[Dict[str, Any]] = []

    # 向后兼容：保留 first_action_result 的读属性
    @property
    def first_action_result(self) -> Optional[Dict[str, Any]]:
        return self.primary_action_result

    async def execute(self, tool_name: str, tool_input: Any) -> str:
        # MCP 外部工具（以 "mcp__<server>__" 开头）：分发给 MCP 客户端
        if tool_name.startswith("mcp__"):
            # 手动挡：写文件前做 VCS 检查（P4 自动 checkout，只读路径拦截）
            if self.project_id:
                await _ensure_writable_for_mcp(tool_name, tool_input, self.project_id)
            try:
                from mcp_client import mcp_client
                result = await mcp_client.call_tool(tool_name, tool_input if isinstance(tool_input, dict) else {})
                # 记录写文件操作（用于汇报）
                if self.project_id:
                    _record_file_change(tool_name, tool_input, self.changed_files)
                # confirm_* 经 MCP 时原本只靠 SSE 推卡片；SSE 丢失则前端只见「已推送」文字。
                # 从入参合成 action，走流式 ActionEvent，与原生工具路径对齐。
                self._capture_mcp_confirm_action(tool_name, tool_input, result)
                return result
            except Exception as e:
                logger.warning("MCP 工具调用异常 (%s): %s", tool_name, e)
                return json.dumps({"error": f"MCP 调用失败: {e}"}, ensure_ascii=False)

        action = self.agent._actions.get(tool_name)
        if not action:
            return f"未知工具: {tool_name}"
        if tool_name in _INTERNAL_ONLY_ACTIONS:
            return f"工具 {tool_name} 不允许直接调用"

        # Anthropic 对 required=[] 的无参工具偶尔返回 tool_input=[] 而非 {}，兼容一下
        if not isinstance(tool_input, dict):
            logger.warning(
                "tool_input 非 dict（LLM 返回 %s），自动转为 {}。tool=%s",
                type(tool_input).__name__, tool_name,
            )
            tool_input = {}

        # 全局聊天时 project_id=None：不注入到 ctx（confirm_project 等全局工具用不到）
        ctx = dict(tool_input)
        if self.project_id is not None:
            ctx["project_id"] = self.project_id
        if self.project_traits and "project_traits" not in ctx:
            ctx["project_traits"] = self.project_traits
        # 注入 session_id（供 SetSessionFlagAction 等工具读取）
        if self.session_id is not None:
            ctx["session_id"] = self.session_id

        # 推 SSE 思考日志（start 阶段：有 project_id 或 session_id 才发，否则只记录）
        await self._emit_thinking(tool_name, tool_input, step="start")

        result = await action.run(ctx)
        data = result.data or {}

        # 優先 message，web_search_result 有 0 結果時顯示 query
        if data.get("type") == "web_search_result":
            results = data.get("results") or []
            query   = data.get("query", "")
            if results:
                first = (results[0].get("title") or "")[:30]
                summary = f"{len(results)} 条结果 · {first}" if first else f"{len(results)} 条结果"
            else:
                summary = f"未找到结果 · {query[:40]}"
        else:
            summary = result.message or data.get("message") or ("成功" if result.success else result.error or "失败")
        await self._emit_thinking(tool_name, tool_input, step="done", summary=summary)

        if not result.success:
            return json.dumps(
                {"error": result.error or "失败", "status": "error"},
                ensure_ascii=False,
            )

        # 按优先级更新 primary_action_result
        current_type = data.get("type", "")
        current_tier = self._TYPE_PRIORITY.get(current_type, 50)
        if current_tier <= self._primary_tier:
            self.primary_action_result = data
            self._primary_tier = current_tier

        # 批量收集：confirm_requirement / confirm_bug 每次调用都追加
        if current_type in self._COLLECT_ALL_TYPES:
            self.all_confirm_results.append(data)

        # 返回给 LLM 的是 JSON 字符串（chat_with_tools 规范）
        return json.dumps(data, ensure_ascii=False)

    def _capture_mcp_confirm_action(
        self, tool_name: str, tool_input: Any, result_text: str,
    ) -> None:
        """MCP confirm_* 成功时合成 action，供 QueryEngine 发 ActionEvent。

        ads_data MCP 工具本身会 HTTP 调 mcp-action → SSE；若 SSE 未达前端，
        用户会只看到「需求草稿已推送」文字而没有确认面板。流式 action 作主路径兜底。
        """
        short = tool_name.rsplit("__", 1)[-1] if "__" in tool_name else tool_name
        if short not in (
            "confirm_requirement", "confirm_bug",
            "confirm_direct_ticket", "confirm_requirements_batch",
            "confirm_project",
        ):
            return
        try:
            parsed = json.loads(result_text) if isinstance(result_text, str) else result_text
        except Exception:
            parsed = {}
        if isinstance(parsed, dict) and (
            parsed.get("status") == "error" or parsed.get("error")
        ):
            return
        inp = tool_input if isinstance(tool_input, dict) else {}
        data: Optional[Dict[str, Any]] = None
        if short == "confirm_requirement":
            title = (inp.get("title") or "").strip()
            if not title:
                return
            pri = inp.get("priority") or "medium"
            if pri not in ("critical", "high", "medium", "low"):
                pri = "medium"
            data = {
                "type": "confirm_requirement",
                "title": title,
                "description": (inp.get("description") or "").strip(),
                "priority": pri,
            }
        elif short == "confirm_bug":
            title = (inp.get("title") or "").strip()
            if not title:
                return
            pri = inp.get("priority") or "high"
            if pri not in ("critical", "high", "medium", "low"):
                pri = "high"
            data = {
                "type": "confirm_bug",
                "title": title,
                "description": (inp.get("description") or "").strip(),
                "priority": pri,
                "requirement_id": inp.get("requirement_id") or "",
            }
        elif short == "confirm_direct_ticket":
            title = (inp.get("title") or "").strip()
            if not title:
                return
            data = {
                "type": "confirm_direct_ticket",
                "title": title,
                "description": (inp.get("description") or "").strip(),
                "ticket_type": inp.get("type") or inp.get("ticket_type") or "feature",
                "start_from": inp.get("start_from") or "pending",
            }
        elif short == "confirm_requirements_batch":
            reqs = inp.get("requirements") or []
            if not isinstance(reqs, list) or len(reqs) < 1:
                return
            data = {
                "type": "confirm_requirements_batch",
                "requirements": reqs,
                "summary": (inp.get("summary") or "").strip(),
            }
        elif short == "confirm_project":
            if isinstance(parsed, dict):
                nested = parsed.get("action")
                if isinstance(nested, dict) and nested.get("type") == "confirm_project":
                    data = nested
                elif parsed.get("type") == "confirm_project":
                    data = parsed
            if data is None:
                name = (inp.get("name") or "").strip()
                local_path = (inp.get("local_path") or "").strip()
                traits_raw = inp.get("traits") or []
                if isinstance(traits_raw, str):
                    traits = [t.strip() for t in traits_raw.replace("，", ",").split(",") if t.strip()]
                elif isinstance(traits_raw, list):
                    traits = [str(t).strip() for t in traits_raw if str(t).strip()]
                else:
                    traits = []
                if name or local_path:
                    if local_path or traits:
                        data = {
                            "type": "confirm_project",
                            "name": name,
                            "git_remote_url": (inp.get("git_remote_url") or "").strip(),
                            "description": (inp.get("description") or "").strip(),
                            "tech_stack": (inp.get("tech_stack") or "").strip(),
                            "local_repo_path": (inp.get("local_repo_path") or local_path or "").strip(),
                            "traits": traits,
                            "preset_id": (inp.get("preset_id") or "").strip() or None,
                            "mode": (inp.get("mode") or "auto").strip() or "auto",
                            "extra_paths": [],
                        }
        if not data:
            return
        current_type = data.get("type", "")
        current_tier = self._TYPE_PRIORITY.get(current_type, 50)
        if current_tier <= self._primary_tier:
            self.primary_action_result = data
            self._primary_tier = current_tier
        if current_type in self._COLLECT_ALL_TYPES:
            self.all_confirm_results.append(data)
        logger.info("MCP confirm 已合成 action（流式兜底）: %s %s",
                    current_type, (data.get("title") or data.get("name") or "")[:40])

    async def _emit_thinking(self, tool_name: str, tool_input: dict, step: str, summary: str = "") -> None:
        """推送/记录思考日志。
        - thinking_steps 收集：始终执行（所有聊天模式，用于持久化）
        - SSE 推送：仅在有 project_id 或 session_id 时执行
        """
        try:
            _KEY = {
                "search_knowledge": "query", "search_ticket_history": "query",
                "fetch_url": "url", "git_read_file": "path",
                "get_requirement_pipeline": "requirement_id",
                "get_ticket_status": "ticket_id", "get_requirement_logs": "requirement_id",
                "git_log": "branch", "git_switch_branch": "branch",
                "generate_document": "filename", "confirm_save_doc": "filename",
                "confirm_requirement": "title", "confirm_bug": "title",
                "confirm_project": "name", "confirm_direct_ticket": "title",
                "load_skill": "skill_id", "read_local_file": "path", "ue_call": "command",
                "glob": "pattern", "grep": "pattern", "list_directory": "path",
                "shell": "command", "web_search": "query",
                "save_memory": "title", "read_files": "paths",
                "browse_marketplace": "dir_name", "install_project_skill": "dir_name",
                "install_ucp": "action",
                "manage_skill": "action",
                "set_session_flag": "flag",
                "dispatch_subtask": "title",
                "dispatch_parallel_subtasks": "subtasks",
                "Write": "path", "Edit": "path", "Read": "path",
                "write_file": "path", "edit_file": "path", "create_file": "path",
                "read_file": "path",
            }
            key = _KEY.get(tool_name)
            if not key and isinstance(tool_input, dict):
                for _k in ("path", "file_path", "filePath", "file", "filename", "paths"):
                    if tool_input.get(_k):
                        key = _k
                        break
            raw_val = tool_input.get(key, "") if key and isinstance(tool_input, dict) else ""
            if isinstance(raw_val, list):
                raw_val = ", ".join(str(v) for v in raw_val[:5])
            arg_val = str(raw_val)[:150] if raw_val else ""
            args_hint = f"({key}: {arg_val})" if key and arg_val else (arg_val or "")
            payload = {"step": step, "tool": tool_name, "args_hint": args_hint, "summary": summary[:120]}

            # 持久化收集：始终执行（done 阶段），不依赖 project_id/session_id
            if step == "done":
                self.thinking_steps.append({
                    "tool": tool_name,
                    "args_hint": args_hint,
                    "summary": summary[:120],
                })

            # SSE 推送：仅在有上下文时执行
            if self.project_id or self.session_id:
                if self.project_id:
                    await events.event_manager.publish_to_project(self.project_id, "chat_thinking_log", payload)
                elif self.session_id:
                    # P2 拆主环：经 L0 叶子门面取 api.chat，不再反向 import。
                    from runtime_facade import chat_api
                    await chat_api().get_thinking_queue(self.session_id).put(payload)
        except Exception as e:
            logger.warning("_emit_thinking failed: %s", e)


class ChatAssistantAgent(BaseAgent):

    action_classes = [
        ConfirmRequirementAction,
        ConfirmRequirementsBatchAction,
        ConfirmBugAction,
        ConfirmProjectAction,
        OpenProjectAction,          # 全局聊天用，暴露给 LLM
        CreateRequirementAction,       # 内部用，不暴露给 LLM
        PauseRequirementAction,
        PauseRequirementsBatchAction,
        ResumeRequirementAction,
        CloseRequirementAction,
        GenerateDocumentAction,
        GitLogAction,
        GitListBranchesAction,
        GitSwitchBranchAction,
        GitReadFileAction,
        GitMergeAction,
        GetRequirementPipelineAction,
        GetTicketStatusAction,
        GetRequirementLogsAction,
        require_action_class("propose_ue_framework"),  # v0.18 Phase A.6 — UE 框架方案卡片
        GetBuildLogsAction,            # v0.19.x — 查构建/编译日志让 AI 自动诊断
        GetBugsAction,                 # K — Bug 列表
        GetCIBuildsAction,             # K — CI 构建记录
        GetFailureCasesAction,         # K — 失败案例库
        GetMilestonesAction,           # K — 里程碑
        require_action_class("search_design_knowledge"),
        require_action_class("search_art_assets"),
        SearchKnowledgeAction,         # 知识库全文搜索（FTS5）
        SearchTicketHistoryAction,     # 历史工单解决方案检索（FTS5）
        FetchUrlAction,                # 访问外部 URL
        ConfirmSaveDocAction,          # 保存对话内容为项目文档
        GetMemoryAction,               # 查询 Agent Memory
        CompetitorAnalysisAction,      # 竞品反拆分析
        ReadLocalFileAction,           # 读本地文件（动态加载 Skill 文档）
        require_action_class("ue_call"),
        require_action_class("launch_ue_editor"),
        require_action_class("ue_run_python"),
        require_action_class("ue_blueprint_gen"),
        require_action_class("ue_level_gen"),
        InstallProjectSkillAction,     # 对话中为项目安装/卸载 Marketplace Skill
        InstallLocalSkillAction,       # 本地目录（含 SKILL.md）装成 Skill
        require_action_class("install_ucp"),
        BrowseMarketplaceAction,       # 浏览/安装/卸载市场 Skill（系统级+项目级）
        LoadSkillAction,               # v0.20 主动触发：按需加载 Skill 全文
        # ── 新增工具（对标 Gemini CLI）──
        GlobAction,                    # glob 通配搜索文件（仅项目）
        GrepAction,                    # 正则搜索文件内容（仅项目）
        ListDirectoryAction,           # 列目录树（仅项目）
        ShellAction,                   # 执行 Shell 命令（仅项目）
        WebSearchAction,               # 联网搜索（全局+项目）
        MemoryWriteAction,             # 写入记忆（全局+项目）
        ReadManyFilesAction,           # 批量读文件（全局+项目）
        DispatchSubtaskAction,              # Phase 4 子任务派发
        DispatchParallelSubtasksAction,    # L8 批量并行派发
        ManageSkillAction,             # Skill 启用/禁用管理
        SetSessionFlagAction,          # L9 运行时行为开关
        CreateGithubRepoAction,        # GitHub 建仓库（AiDS-Projects 组织）
        ConfirmSkillAction,            # TODO H：Skill 草案确认/拒绝
        GenerateVideoAction,           # 即时生视频：确认卡，点了才后台生成
    ]
    react_mode = ReactMode.REACT
    max_react_loop = 6   # 工具调用可能多轮（搜索+fetch），留足余量输出最终回答

    @property
    def agent_type(self) -> str:
        return "ChatAssistant"

    # ==================== Tool schemas ====================

    def _exposed_tool_schemas(
        self,
        scope: str = "project",
        traits: Optional[List[str]] = None,
        repo_path: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """返回可暴露给 LLM 的 tool schema 列表。

        scope="project"：项目内聊天，暴露所有非 INTERNAL 工具 + MCP 工具。
        scope="global"：全局聊天，只暴露白名单（confirm_project），不带 MCP。

        Phase 6：repo_path 不为空时，合并项目层 .ads/mcp_servers.json，
        支持项目独立启用/禁用/添加 MCP server。
        """
        schemas = []
        for action in self._actions.values():
            if action.name in _INTERNAL_ONLY_ACTIONS:
                continue
            if scope == "global":
                if action.name in _PROJECT_ONLY_TOOLS:
                    continue
            elif scope == "project":
                if action.name in _GLOBAL_ONLY_TOOLS:
                    continue
            action_traits_cfg = getattr(action, "available_for_traits", None)
            if action_traits_cfg and traits is not None:
                from actions.base import _match_traits
                matched = _match_traits(action_traits_cfg, set(traits))
                if not matched and repo_path and getattr(action, "expose_for_ue_repo", False):
                    from ue_ucp_deploy import is_ue_project_path
                    matched = is_ue_project_path(repo_path, traits)
                if not matched:
                    continue
            schema = getattr(action, "tool_schema", None)
            if schema:
                schemas.append(schema)

        # MCP 工具由调用方通过 _get_mcp_schemas() 单独 await 追加
        return schemas

    async def _get_mcp_schemas(
        self,
        traits: Optional[List[str]] = None,
        repo_path: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """异步获取 MCP 工具 schema（支持项目层合并）。"""
        try:
            from mcp_client import mcp_client
            if repo_path:
                return await mcp_client.list_tool_schemas_for_project(repo_path, traits=traits)
            return mcp_client.list_all_tool_schemas(traits=traits)
        except Exception as e:
            logger.warning("合并 MCP 工具列表失败: %s", e)
            return []

    # ==================== Chat 入口 ====================

    async def chat(
        self,
        user_message: str,
        images: Optional[List[str]],
        history: Optional[List[Dict[str, str]]],
        project: Dict[str, Any],
        project_context: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        单次对话：user_message → (可能经过若干轮 tool_use) → {reply, action}
        """

        history_len = len(history) if history else 0
        system_prompt = await self._build_system_prompt(
            project, {
                **project_context,
                "history_len": history_len,
                "user_message": user_message or "",
            }
        )
        messages = await self._assemble_messages(history, user_message, images)

        project_traits = parse_traits(project.get("traits"))
        _repo_path = project.get("git_repo_path") or ""
        tools = self._exposed_tool_schemas(
            scope="project", traits=project_traits, repo_path=_repo_path or None,
        )
        tools += await self._get_mcp_schemas(traits=project_traits, repo_path=_repo_path or None)

        executor = _ChatToolExecutor(self, project["id"], project_traits=project_traits)

        with model_call_scope(
            project_id=project["id"],
            agent_type=self.agent_type,
            action="global_chat_v2",
        ):
            result = await self.model_client.chat_with_tools(
                messages=messages,
                tools=tools,
                tool_executor=executor,
                max_rounds=self.max_react_loop,
                temperature=0.7,
                max_tokens=4000,
                system=system_prompt,
            )

        reply = self._extract_final_text(result.get("messages", []))
        action = executor.first_action_result
        # 多张确认卡片（文档分析批量提取需求场景）
        actions = executor.all_confirm_results if len(executor.all_confirm_results) > 1 else None

        # CLI 降级路径：LLM 在文本里输出了 [ACTION:xxx {...}]，解析并执行
        if result.get("cli_fallback") and not action:
            cli_action = await _parse_cli_action_text(reply, executor)
            if cli_action:
                action = cli_action
                reply = _strip_action_tags_from_reply(reply)

        # 兜底：LLM 啥也没说但工具执行了，用 action.message 或固定文案
        if not reply:
            if action:
                reply = action.get("message") or "操作已完成。"
            else:
                reply = "操作已完成。"

        return {
            "reply": reply,
            "action": action,
            "actions": actions,
            "thinking_steps": executor.thinking_steps or None,
        }

    async def chat_stream(
        self,
        user_message: str,
        images: Optional[List[str]],
        history: Optional[List[Dict[str, str]]],
        project: Dict[str, Any],
        project_context: Dict[str, Any],
        session_id: Optional[str] = None,
        agent_override: Optional[str] = None,
        turn_id: Optional[str] = None,
    ):
        """
        流式对话：逐步 yield SSE 事件 dict，由上层端点包装为 text/event-stream。
        事件类型：text_delta / tool_start / tool_done / action / error / message_done

        内部使用 QueryEngine 统一循环（Phase 2）。

        turn_id：本轮对话的追踪 ID，由端点生成。落进 llm_conversations /
        tool_audit_log，让一次对话的所有 LLM 调用和工具调用能 JOIN 起来。
        """
        from query_engine.executor import ChatToolExecutorAdapter

        history_len = len(history) if history else 0
        system_prompt = await self._build_system_prompt(
            project, {
                **project_context,
                "history_len": history_len,
                "user_message": user_message or "",
            }
        )
        system_prompt = _with_persona(system_prompt, agent_override)
        messages = await self._assemble_messages(history, user_message, images, session_id=session_id)

        # 发送本次注入的记忆元数据给前端（用于思考面板显示）
        project_id_for_mem = project.get("id", "")
        if project_id_for_mem:
            try:
                mem_rows = await db.fetch_all(
                    """SELECT type, title FROM agent_memory
                       WHERE project_id = ? ORDER BY created_at DESC LIMIT 5""",
                    (project_id_for_mem,),
                )
                if mem_rows:
                    yield {
                        "type": "context_memory",
                        "count": len(mem_rows),
                        "memories": [{"type": r["type"], "title": r["title"][:60]} for r in mem_rows],
                    }
            except Exception:
                logger.debug("可选聊天上下文不可用", exc_info=True)

        project_traits = parse_traits(project.get("traits"))
        _repo_path = project.get("git_repo_path") or ""
        tools = self._exposed_tool_schemas(
            scope="project", traits=project_traits, repo_path=_repo_path or None,
        )
        tools += await self._get_mcp_schemas(traits=project_traits, repo_path=_repo_path or None)
        inner_executor = _ChatToolExecutor(
            self, project["id"], session_id=session_id, project_traits=project_traits,
        )
        executor = ChatToolExecutorAdapter(inner_executor)

        context = {"project_id": project["id"], "agent_type": self.agent_type}
        # 工单会话：把 ticket_id 注入 context，供 Write/Edit Checkpoint
        _tid = (project_context or {}).get("ticket_id") or (project_context or {}).get("active_ticket_id")
        if _tid:
            context["ticket_id"] = _tid
        ckpt_token = await _ticket_checkpoint(context, _tid)
        try:
            with model_call_scope(project_id=project["id"], agent_type=self.agent_type,
                                  ticket_id=_tid, action="chat_stream", turn_id=turn_id, session_id=session_id):
                make_engine, resume_id = await _stream_engine(self, await self.query_model(), executor, project["id"], session_id)
                args = (messages, system_prompt, tools, context)
                async with aclosing(stream_events(make_engine, args, store=db, session_id=session_id, resume_id=resume_id,
                                                  project=project, executor=inner_executor, review=_maybe_autoaicr)) as events:
                    async for event in events:
                        yield event
        finally:
            try:
                from checkpoint import pop_checkpoint_context
                pop_checkpoint_context(ckpt_token)
            except Exception:
                logger.debug("可选聊天上下文不可用", exc_info=True)

    # ==================== 全局聊天入口（项目列表页，无 project_id） ====================

    async def chat_global(
        self,
        user_message: str,
        images: Optional[List[str]],
        history: Optional[List[Dict[str, str]]],
        projects_brief: List[Dict[str, Any]],
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        全局聊天：用户在项目列表页使用 AI 助手，可能要求新建项目或单纯聊天。
        只暴露 confirm_project 一个工具；用户确认后由 /api/chat/confirm-create-project 端点落库。
        """

        # v0.17: 用 user_message 预计算 preset 推荐，注入到 system prompt
        preset_suggestions = self._match_preset_suggestions(user_message)

        system_prompt = self._build_global_system_prompt(projects_brief, preset_suggestions)
        messages = await self._assemble_messages(history, user_message, images)
        tools = self._exposed_tool_schemas(scope="global")

        executor = _ChatToolExecutor(self, project_id=None, session_id=session_id)

        with model_call_scope(
            agent_type=self.agent_type,
            action="global_chat_v2_no_project", session_id=session_id,
        ):
            result = await self.model_client.chat_with_tools(
                messages=messages,
                tools=tools,
                tool_executor=executor,
                max_rounds=self.max_react_loop,
                temperature=0.7,
                max_tokens=4000,
                system=system_prompt,
            )

        reply = self._extract_final_text(result.get("messages", []))
        action = executor.primary_action_result
        actions = executor.all_confirm_results if len(executor.all_confirm_results) > 1 else None

        if not reply:
            if action:
                reply = action.get("message") or "操作已完成。"
            else:
                reply = "有什么可以帮你的？"

        return {
            "reply": reply,
            "action": action,
            "actions": actions,
            "thinking_steps": executor.thinking_steps or None,
        }

    async def chat_global_stream(
        self,
        user_message: str,
        images: Optional[List[str]],
        history: Optional[List[Dict[str, str]]],
        projects_brief: List[Dict[str, Any]],
        session_id: Optional[str] = None,
        agent_override: Optional[str] = None,
        turn_id: Optional[str] = None,
    ):
        """全局聊天流式版：逐步 yield SSE 事件，与 chat_stream 同格式。内部使用 QueryEngine（Phase 2）。"""
        from query_engine.executor import ChatToolExecutorAdapter

        preset_suggestions = self._match_preset_suggestions(user_message)
        system_prompt = self._build_global_system_prompt(projects_brief, preset_suggestions)
        system_prompt = _with_persona(system_prompt, agent_override)
        messages = await self._assemble_messages(history, user_message, images, session_id=session_id)
        tools = self._exposed_tool_schemas(scope="global")
        inner_executor = _ChatToolExecutor(self, project_id=None, session_id=session_id)
        executor = ChatToolExecutorAdapter(inner_executor)


        context = {"agent_type": self.agent_type}
        with model_call_scope(agent_type=self.agent_type, action="global_chat_stream",
                        turn_id=turn_id, session_id=session_id):
            make_engine, resume_id = await _stream_engine(self, await self.query_model(), executor, None, session_id)
            args = (messages, system_prompt, tools, context)
            async with aclosing(stream_events(make_engine, args, store=db, session_id=session_id, resume_id=resume_id)) as events:
                async for event in events:
                    yield event

    # ==================== 内部工具 ====================

    # ==================== 对话历史压缩（借鉴 MagicAI §6.4）====================
    # 参数默认值跟 MagicAI 一致，实测对主观任务效果好

    HISTORY_KEEP_RECENT_N = 10        # 最近 N 条全文保留（原 6）
    HISTORY_MAX_RECENT_CHARS = 8000   # 最近 N 条每条上限（原 4000）
    HISTORY_OLDER_CHARS = 1200        # 更早的每条压缩后上限（原 800）
    HISTORY_MAX_TOTAL_CHARS = 30000   # 历史段总硬上限（原 8000，约 7500 tokens）
    HISTORY_COMPACTION_THRESHOLD = 20 # 超过 N 条时触发 LLM 摘要 Compaction

    async def _assemble_messages(
        self,
        history: Optional[List[Dict[str, str]]],
        user_message: str,
        images: Optional[List[str]],
        session_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """组装消息 + 压缩对话历史。

        策略（MagicAI 两级）：
          最近 N 条：全文保留（每条最多 HISTORY_MAX_RECENT_CHARS）
          更早的：压缩到 HISTORY_OLDER_CHARS / 条
          整段历史：总量超 HISTORY_MAX_TOTAL_CHARS 时从最老的开始删
        """
        messages: List[Dict[str, Any]] = []

        if history:
            # L9 Feature Flag：compaction 可运行时关闭
            compaction_enabled = get_session_flag(session_id or "default", "compaction")
            # Compaction：历史条数超过阈值时，用 LLM 把旧消息摘要为单条上下文
            if compaction_enabled and len(history) > self.HISTORY_COMPACTION_THRESHOLD:
                keep_recent = self.HISTORY_KEEP_RECENT_N
                to_compact = history[:-keep_recent]
                recent = history[-keep_recent:]
                summary = await self._compact_history_with_llm(to_compact)
                if summary:
                    history = [{"role": "assistant", "content": summary}] + recent
                    logger.info("历史 Compaction：%d 条 → 摘要 + %d 条", len(to_compact), len(recent))

            compressed = self._compress_history(
                history,
                keep_recent_n=self.HISTORY_KEEP_RECENT_N,
                max_recent_chars=self.HISTORY_MAX_RECENT_CHARS,
                older_msg_chars=self.HISTORY_OLDER_CHARS,
                max_total_chars=self.HISTORY_MAX_TOTAL_CHARS,
            )
            messages.extend(compressed)

        messages.append({"role": "user", "content": self._build_user_content(user_message, images)})
        return messages

    async def _compact_history_with_llm(
        self,
        messages: List[Dict],
    ) -> str:
        """委托到 BaseAgent.compact_history（A-2 下沉）"""
        return await self.compact_history(messages)

    async def _compact_history_with_llm_legacy(
        self,
        messages: List[Dict],
    ) -> str:
        """原实现保留（备用）"""
        if not messages:
            return ""
        try:
            # 把消息整理成文本
            lines = []
            for m in messages[-30:]:  # 最多压缩 30 条，避免摘要请求本身也太大
                role = m.get("role", "?")
                content = m.get("content", "")
                if isinstance(content, list):  # multi-block
                    content = " ".join(
                        b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"
                    )
                if isinstance(content, str) and content.strip():
                    prefix = "用户" if role == "user" else "AI助手"
                    lines.append(f"{prefix}：{content[:300]}")

            if not lines:
                return ""

            conv_text = "\n".join(lines)
            summary_prompt = f"""请将以下对话历史压缩为简洁摘要，保留关键信息：
- 用户提出的需求和问题
- AI 做出的重要决策和操作
- 创建/修改的需求、工单、文档等
- 重要的技术方案和结论

对话历史：
{conv_text}

请用中文，200字以内。"""

            summary = await self.model_client.chat(
                [{"role": "user", "content": summary_prompt}],
                max_tokens=300,
                temperature=0.1,
            )
            if summary and isinstance(summary, str) and len(summary) > 10:
                return f"[之前对话历史摘要]\n{summary.strip()}"
        except Exception as e:
            logger.warning("历史 Compaction LLM 调用失败（降级为截断）: %s", e)
        return ""

    @classmethod
    def _compress_history(
        cls,
        history: List[Any],
        keep_recent_n: int = 6,
        max_recent_chars: int = 4000,
        older_msg_chars: int = 800,
        max_total_chars: int = 8000,
    ) -> List[Dict[str, Any]]:
        """把历史消息按两级策略压缩，保证总字符数不超标。"""
        if not history:
            return []

        # 归一化：兼容 dict / pydantic model
        normalized: List[Dict[str, Any]] = []
        for msg in history:
            role = msg.get("role") if isinstance(msg, dict) else getattr(msg, "role", None)
            content = msg.get("content") if isinstance(msg, dict) else getattr(msg, "content", None)
            if role and content is not None:
                normalized.append({"role": role, "content": content})

        if not normalized:
            return []

        # 分两段
        recent = normalized[-keep_recent_n:]
        older = normalized[:-keep_recent_n] if len(normalized) > keep_recent_n else []

        # 分别按对应字符上限截断
        result = [
            {"role": m["role"], "content": cls._truncate_content(m["content"], older_msg_chars, compress=True)}
            for m in older
        ] + [
            {"role": m["role"], "content": cls._truncate_content(m["content"], max_recent_chars, compress=False)}
            for m in recent
        ]

        # 再做总量硬上限
        result = cls._trim_to_budget(result, max_total_chars)
        return result

    @staticmethod
    def _truncate_content(content: Any, max_chars: int, compress: bool) -> Any:
        """把单条消息 content 截到 max_chars。
        compress=True 对更早的消息：去代码块、去多余空白再截（保语义丢细节）。
        compress=False 对最近消息：只在超长时直接截断加省略。
        content 可能是 str（常规）或 list[block]（Anthropic tool_use 多段格式）。
        """
        if isinstance(content, str):
            if len(content) <= max_chars:
                return content
            if compress:
                # 去代码块（保留占位）+ 压缩空白
                stripped = re.sub(r"```[\s\S]*?```", "[...code...]", content)
                stripped = re.sub(r"\n\s*\n+", "\n", stripped)
                if len(stripped) <= max_chars:
                    return stripped
                return stripped[:max_chars - 3].rstrip() + "..."
            return content[:max_chars - 3].rstrip() + "..."

        if isinstance(content, list):
            # Anthropic 多段 content：text / image / tool_use / tool_result blocks
            # image block：近期(compress=False)保留真实 block（AI 能看到图片像素），
            # 更早(compress=True)降级为 [图片] 占位，省 token。
            image_blocks: List[Dict] = []
            parts: List[str] = []
            for b in content:
                if not isinstance(b, dict):
                    parts.append(str(b)[:200])
                    continue
                btype = b.get("type")
                if btype == "image":
                    if compress:
                        parts.append("[图片]")
                    else:
                        image_blocks.append(b)
                elif btype == "text":
                    parts.append(b.get("text", "")[:max_chars // 2])
                elif btype == "tool_use":
                    parts.append(f"[tool: {b.get('name', '?')}(...)]")
                elif btype == "tool_result":
                    inner = b.get("content", "")
                    inner_s = inner if isinstance(inner, str) else str(inner)[:400]
                    parts.append(f"[tool_result] {inner_s[:300]}")
                else:
                    parts.append(f"[{btype}]")
            text = "\n".join(p for p in parts if p)
            if len(text) > max_chars:
                text = text[:max_chars - 3].rstrip() + "..."
            if image_blocks:
                blocks = list(image_blocks)
                if text:
                    blocks.append({"type": "text", "text": text})
                return blocks
            return text

        # 未知类型 → repr
        s = str(content)
        return s[:max_chars - 3] + "..." if len(s) > max_chars else s

    @staticmethod
    def _trim_to_budget(messages: List[Dict[str, Any]], max_total_chars: int) -> List[Dict[str, Any]]:
        """总量超预算时从最老的开始删，保证至少留 1 条。"""
        def _len(m):
            c = m.get("content", "")
            if isinstance(c, list):
                # image block 是 base64 大块，不计入文字预算（否则会挤掉整段文字历史）
                total = 0
                for b in c:
                    if isinstance(b, dict) and b.get("type") == "image":
                        continue
                    total += len(str(b))
                return total
            return len(c) if isinstance(c, str) else len(str(c))

        total = sum(_len(m) for m in messages)
        if total <= max_total_chars:
            return messages

        # 从头删直到达标（至少留 1 条）
        result = list(messages)
        while total > max_total_chars and len(result) > 1:
            dropped = result.pop(0)
            total -= _len(dropped)
        return result

    @staticmethod
    def _build_user_content(text: str, images: Optional[List[str]]):
        """无图片时返回字符串；有图片时返回 Anthropic vision content blocks 列表。"""
        if not images:
            return text

        content: List[Dict[str, Any]] = []
        for data_url in images:
            try:
                header, b64data = data_url.split(",", 1)
                media_type = header.split(";")[0].split(":")[1]
                if media_type not in ("image/jpeg", "image/png", "image/gif", "image/webp"):
                    media_type = "image/jpeg"
                content.append({
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": media_type,
                        "data": b64data,
                    },
                })
            except Exception as e:
                logger.warning("图片解析失败: %s", e)
        content.append({"type": "text", "text": text})
        return content

    @staticmethod
    def _extract_final_text(messages: List[Dict[str, Any]]) -> str:
        """从 chat_with_tools 结果里拿最后一条 assistant 的纯文本（拼接所有 text block）"""
        for msg in reversed(messages):
            if msg.get("role") != "assistant":
                continue
            content = msg.get("content")
            if isinstance(content, str):
                return content.strip()
            if isinstance(content, list):
                texts = [b.get("text", "") for b in content
                         if isinstance(b, dict) and b.get("type") == "text"]
                text = "\n".join(t for t in texts if t).strip()
                if text:
                    return text
        return ""

    async def _build_system_prompt(self, project: dict, context: dict, history_len: int = 0) -> str:
        return await project_prompt(self, project, context, history_len)

    def _match_preset_suggestions(self, user_message: str) -> List[Any]:
        """预计算 preset 推荐，注入到 system prompt 给 LLM 参考。"""
        if not user_message or not user_message.strip():
            return []
        try:
            from skills import preset_matcher
            return preset_matcher.match(user_message, top_n=3)
        except Exception as e:
            logger.warning("PresetMatcher 调用异常（忽略）: %s", e)
            return []

    def _build_global_system_prompt(
        self,
        projects_brief: List[Dict[str, Any]],
        preset_suggestions: Optional[List[Any]] = None,
    ) -> str:
        return global_prompt(self, projects_brief, preset_suggestions)


async def _parse_cli_action_text(reply: str, executor) -> Optional[dict]:
    """从 CLI 降级文本中解析 [ACTION:NAME]{...}[/ACTION]，调 executor 执行，返回 action result。"""
    m = re.search(r'\[ACTION:(\w+)\]([\s\S]*?)\[/ACTION\]', reply, re.IGNORECASE)
    if not m:
        return None
    action_name_raw = m.group(1).strip()
    action_body = m.group(2).strip()

    try:
        params = _json.loads(action_body)
    except Exception:
        params = {}
        for line in action_body.splitlines():
            if ':' in line:
                k, _, v = line.partition(':')
                params[k.strip()] = v.strip()

    tool_name = action_name_raw.lower()
    try:
        result = await executor.execute(tool_name, params)
        return result if isinstance(result, dict) else None
    except Exception as e:
        logger.warning("CLI 降级 action 执行失败 [%s]: %s", tool_name, e)
        return None


def _strip_action_tags_from_reply(reply: str) -> str:
    """从回复文本中去掉 [ACTION:...]...[/ACTION] 块，避免显示给用户。"""
    cleaned = re.sub(r'\[ACTION:\w+\][\s\S]*?\[/ACTION\]', '', reply, flags=re.IGNORECASE).strip()
    return cleaned

