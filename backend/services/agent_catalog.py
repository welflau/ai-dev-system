"""Build operator-facing agent cards and the scheduler queue snapshot."""
from collections import Counter
import inspect
import re

from repositories.tickets import pending_for_dispatch
from time_utils import elapsed_seconds


def _extract_prompt_preview(action_inst) -> str:
    """
    从 Action.run() 源码里提取 instruction= 字符串（静态文字部分）。
    返回最多 300 字符的预览；找不到则返回 action.description。
    """
    try:
        source = inspect.getsource(action_inst.run)
        # 提取所有 instruction= "..." 或 instruction= f"..." 的静态文字
        matches = re.findall(
            r'instruction\s*=\s*(?:f?)(?:"""(.*?)"""|\'\'\'(.*?)\'\'\'|"(.*?)"|\'(.*?)\')',
            source, re.DOTALL,
        )
        parts = []
        for m in matches:
            text = next((t for t in m if t), "").strip()
            if text and len(text) > 4:
                # 去掉 f-string 中的变量插值部分，保留文字骨架
                text = re.sub(r'\{[^}]+\}', '{…}', text)
                parts.append(text)
        if parts:
            combined = "\n---\n".join(parts)
            return combined[:400]
    except (OSError, TypeError, StopIteration):
        pass
    return action_inst.description or ""


# ChatAssistant 系统提示词的结构摘要（静态）
_CHAT_ASSISTANT_PROMPT_SUMMARY = """## 身份
AI 自动开发系统的智能助手，服务于当前项目的全流程开发。

## 核心能力
- **需求管理**：confirm_requirement / confirm_requirements_batch（识别单条/多条需求）
- **直接工单**：confirm_direct_ticket（识别原子任务，不拆单直接执行）
- **BUG 管理**：confirm_bug（识别缺陷，不自动创建）
- **需求状态**：pause / resume / close / pause_requirements_batch
- **仓库操作**：git_log / git_list_branches / git_switch_branch / git_merge / git_read_file
- **进度诊断**：get_requirement_pipeline / get_ticket_status / get_requirement_logs
- **文件操作**：glob（通配搜索）/ grep（内容搜索）/ list_directory / read_files / shell
- **知识检索**：search_knowledge（知识库）/ search_ticket_history（历史工单）/ web_search（联网）
- **文档生成**：generate_document / confirm_save_doc
- **Skill 管理**：load_skill / browse_marketplace / install_project_skill
- **子任务派发**：dispatch_subtask（创建子 Ticket）

## 需求 vs 直接工单 判断规则
遇到用户想创建功能时，先判断规模：
- **用 confirm_direct_ticket（直接工单）**：
  - 用户明确说「**创建工单/建个工单/加个工单**」（含"工单"二字，最高优先级）
  - 原子任务，≤4h，一次完成；含「修复/加一个/调整/改/更新/删除」
  - 描述非常具体，知道改哪个文件/类/函数
- **用 confirm_requirement（需求）**：
  - 大功能/新系统/新模块，需要 AI 拆分多个子工单
  - 用户含「系统/模块/流程/完整/架构」等词
  - 用户说「创建需求/提需求」（含"需求"而不含"工单"）
- **判断不确定时**：默认用 confirm_requirement

confirm_direct_ticket 的 start_from 参数选择：
- pending：描述模糊，需要 AI 规划架构后再开发
- architecture_done：描述清晰，已知技术方案，可直接开发
- development_in_progress：非常具体（如"修改 X 文件的 Y 函数"），立即开始

## 搜索优先级
问系统/文档 → search_knowledge；问代码 → grep/glob；问外部 → web_search（明确说联网时立即执行）

## 判断准则
- 用户询问 ≠ 要求执行；只有明确说"帮我创建/上报/关闭"才调用行动工具
- 多步操作可在同一轮连续调用多个工具（ReAct 循环）
- 信息已在上下文中 → 直接回答，不重复调工具""".strip()


def _schema(action):
    try:
        source = inspect.getsource(action.run)
    except (OSError, TypeError):
        source = ""
    if "ActionNode" in source:
        for line in source.splitlines():
            if "expected_type=" in line:
                name = line.split("expected_type=", 1)[1].split(",")[0].split(")")[0].strip()
                return {"type": name, "mode": "ActionNode"}
    return {"type": "legacy", "mode": "legacy"}


def _action_card(name, action):
    if not action:
        return {"name": name, "description": "", "schema": {"mode": "unknown"}}
    return {"name": name, "description": action.description, "schema": _schema(action),
            "prompt_preview": _extract_prompt_preview(action)}


def agent_cards(orchestrator, catalog_action):
    agents = []
    icons = {
        "ProductAgent": "📝", "ArchitectAgent": "🏗️", "DevAgent": "💻",
        "TestAgent": "🧪", "ReviewAgent": "🔍", "DeployAgent": "🚀",
    }
    roles = {
        "ProductAgent": "产品经理 — 需求拆单 + 产品验收",
        "ArchitectAgent": "架构师 — 增量架构设计",
        "DevAgent": "开发工程师 — 代码开发 + 自测",
        "TestAgent": "测试工程师 — 5层质量测试",
        "ReviewAgent": "代码审查 — 读取实际代码审查",
        "DeployAgent": "运维工程师 — 三环境部署",
    }

    for name, agent in orchestrator.agents.items():
        action_details = [_action_card(n, catalog_action(n)) for n in agent.list_actions()]
        # 状态信息
        status_info = orchestrator._agent_status.get(name, {})

        agents.append({
            "name": name,
            "icon": icons.get(name, "🤖"),
            "role": roles.get(name, name),
            "enabled": True,
            "react_mode": agent.react_mode.value if hasattr(agent.react_mode, 'value') else "single",
            "watch_actions": list(agent.watch_actions) if agent.watch_actions else [],
            "actions": action_details,
            "status": status_info.get("status", "idle"),
            "completed_count": status_info.get("completed_count", 0),
            "error_count": status_info.get("error_count", 0),
        })
    _include_chat_assistant(agents, orchestrator)
    return {"agents": agents}


def _include_chat_assistant(agents, orchestrator):
    # ChatAssistant：补充 agent_prompt 和正确的 Actions 信息
    # （ChatAssistant 可能已在 orchestrator.agents 里，也可能不在——统一处理）
    chat_entry = next((a for a in agents if a["name"] == "ChatAssistant"), None)
    if chat_entry:
        # 已在列表里，补充 agent_prompt 和图标
        chat_entry["icon"] = "💬"
        chat_entry["role"] = "AI 助手 — 聊天 + 工具调用"
        chat_entry["agent_prompt"] = _CHAT_ASSISTANT_PROMPT_SUMMARY
        # 用 ChatAssistantAgent 的真实 Actions 补全描述
        try:
            _ca = orchestrator.agents["ChatAssistant"]
            chat_entry["actions"] = [
                {
                    "name": act_name,
                    "description": act_inst.description,
                    "schema": {"mode": "chat"},
                    "prompt_preview": "",
                }
                for act_name, act_inst in _ca._actions.items()
            ]
        except (AttributeError, TypeError, KeyError):
            pass
    else:
        agents.append({
            "name": "ChatAssistant",
            "icon": "💬",
            "role": "AI 助手 — 聊天 + 工具调用",
            "enabled": True,
            "react_mode": "react",
            "watch_actions": [],
            "actions": [],
            "status": "idle",
            "completed_count": 0,
            "error_count": 0,
            "agent_prompt": _CHAT_ASSISTANT_PROMPT_SUMMARY,
        })


async def queue_snapshot(orchestrator, store):
    # ── 正在处理的工单（_agent_status 里 working 的条目）──
    active = []
    for name, info in orchestrator._agent_status.items():
        if info.get("status") == "working":
            started = info.get("started_at")
            elapsed_s = 0
            if started:
                try:
                    elapsed_s = int(elapsed_seconds(started))
                except (TypeError, ValueError, AttributeError, OverflowError, OSError):
                    pass
            active.append({
                "agent":       name,
                "action":      info.get("action", ""),
                "ticket_id":   info.get("ticket_id", ""),
                "ticket_title": info.get("ticket_title", ""),
                "started_at":  started,
                "elapsed_s":   elapsed_s,
            })

    # ── 待处理队列（actionable 状态的工单，未在 _processing 中）──
    try:
        actionable = await orchestrator._get_all_actionable_statuses()
        queue = await pending_for_dispatch(store, actionable, orchestrator._processing)
    except Exception as e:
        queue = []

    # 待处理按状态聚合
    queue_summary = dict(Counter(r["status"] for r in queue))

    return {
        "max_concurrent":     orchestrator._MAX_CONCURRENT_PER_PROJECT,
        "processing_count":   len(orchestrator._processing),
        "processing_tickets": list(orchestrator._processing),
        "active_agents":      active,
        "queue_count":        len(queue),
        "queue_summary":      queue_summary,
        "queue_preview":      queue[:5],
    }
