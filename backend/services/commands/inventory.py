"""当前会话、Agent、技能和审查规则的斜杠命令。"""
from pathlib import Path
from typing import Optional
import json as _j

import database
from repositories import chat_recording, pack_records, projects as project_repo
from runtime_facade import registered_agents, skill_catalog
from services.commands import CommandResult


async def _cmd_skills(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """列出当前已加载的 Skills 和全局 Rules"""
    try:
        skill_loader = skill_catalog()

        # 获取项目 traits + enabled_packs
        traits = []
        repo_path = ""
        _enabled_packs = None
        if project_id:
            row = await project_repo.repo_and_traits(database.db, project_id)
            if row:
                raw = row.get("traits") or "[]"
                traits = _j.loads(raw) if isinstance(raw, str) else list(raw or [])
                repo_path = row.get("git_repo_path") or ""
            _enabled_packs = set(await pack_records.project_names(database.db, project_id))

        # Skills
        skill_ids = skill_loader.get_skills_for_agent("ChatAssistant", traits=traits, enabled_packs=_enabled_packs)
        all_status = skill_loader.get_all_skills_status()

        skill_lines = []
        for sid in skill_ids:
            cfg = all_status.get(sid, {})
            name = cfg.get("name", sid)
            desc = cfg.get("description", "")[:60]
            src = "market" if cfg.get("source") == "marketplace" else "built-in"
            pack_tag = f" `pack:{skill_loader.skills[sid].get('pack')}`" if skill_loader.skills[sid].get("pack") else ""
            skill_lines.append(f"  • **{name}** `[{src}]`{pack_tag} — {desc}")

        # 全局 Rules（当前生效）
        rule_ids = skill_loader.get_rules_for_context(traits=traits, enabled_packs=_enabled_packs)
        rule_lines = []
        for rid in rule_ids:
            cfg = skill_loader.rules.get(rid, {})
            desc = cfg.get("description", "")[:60]
            tag = "always" if cfg.get("alwaysApply") else ("scene:" + cfg.get("scene", "")) if cfg.get("scene") else "traits"
            pack_tag = f" `pack:{cfg['pack']}`" if cfg.get("pack") else ""
            rule_lines.append(f"  • `{rid}` `[{tag}]`{pack_tag} — {desc}")

        # 项目规则来源
        proj_rule_summary = ""
        if repo_path:
            sources = []
            if (Path(repo_path) / "CLAUDE.md").exists():
                sources.append("CLAUDE.md")
            if (Path(repo_path) / "ADS.md").exists():
                sources.append("ADS.md")
            if (Path(repo_path) / ".claude" / "rules").exists():
                sources.append(".claude/rules/")
            if (Path(repo_path) / ".ads" / "rules").exists():
                sources.append(".ads/rules/")
            if sources:
                proj_rule_summary = f"\n\n**项目规则来源**：{', '.join(sources)}"

        parts = []
        if skill_lines:
            parts.append(f"**Skills（{len(skill_lines)} 个）**\n" + "\n".join(skill_lines))
        else:
            parts.append("**Skills**：当前无已加载 Skill")
        if rule_lines:
            parts.append(f"**全局 Rules（{len(rule_lines)} 条）**\n" + "\n".join(rule_lines))
        if proj_rule_summary:
            parts.append(proj_rule_summary.strip())

        return CommandResult(success=True, output="\n\n".join(parts))
    except Exception as e:
        return CommandResult(success=False, output=f"获取 Skills/Rules 失败: {e}")


async def _cmd_aicr_rules(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """列出 AICR 规则"""
    from skills.frontmatter import _parse_frontmatter
    scene = (args or "").strip().lower() or "all"
    rules_dir = Path(__file__).resolve().parents[2] / "skills" / "rules" / "workflow"
    output_parts = []
    scenes = []
    if scene in ("autoaicr", "all"):
        scenes.append(("AutoAICR", "autoaicr.md"))
    if scene in ("precommit", "all"):
        scenes.append(("PreCommit", "precommit.md"))
    for label, filename in scenes:
        path = rules_dir / filename
        if path.exists():
            _, body = _parse_frontmatter(path.read_text(encoding="utf-8"))
            output_parts.append(f"## {label} 规则\n\n{body.strip()}")
    if project_id:
        try:
            skill_loader = skill_catalog()
            repo_path = await project_repo.get_repo_path(database.db, project_id, missing="")
            if repo_path:
                proj_scene = None if scene == "all" else scene
                proj_rules = skill_loader.load_project_rules(repo_path, scene=proj_scene)
                if proj_rules:
                    output_parts.append(f"## 项目规则（.ads/rules/）\n\n{proj_rules}")
        except Exception:
            pass
    return CommandResult(
        success=True,
        output="\n\n---\n\n".join(output_parts) if output_parts else "无规则"
    )


async def _cmd_context(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """查看当前 session context token 使用分布"""
    try:
        session_id = context.get("session_id", "")
        history = context.get("history") or []

        from session_flags import get_all_session_flags
        flags = get_all_session_flags(session_id or "default")
        budget = flags.get("budget_tokens", 300_000)

        # 估算各段 token（粗略：1 token ≈ 4 字符）
        def est(text: str) -> int:
            return max(1, len(str(text)) // 4)

        history_tokens = sum(est(m.get("content", "")) for m in history)
        history_msgs = len(history)

        # 最近一次 LLM 调用的 token 数（从 DB 取）
        last_call_tokens = 0
        if session_id:
            try:
                row = await chat_recording.last_call_tokens(database.db, project_id if project_id != "__global__" else None, session_id)
                if row:
                    last_call_tokens = (row.get("input_tokens") or 0) + (row.get("output_tokens") or 0)
            except Exception:
                pass

        pct = min(100, round(history_tokens / budget * 100, 1)) if budget else 0
        bar_len = min(30, int(pct / 100 * 30))
        bar = "█" * bar_len + "░" * (30 - bar_len)

        lines = [
            "**Context 使用情况**\n",
            f"对话历史：约 {history_tokens:,} tokens（{history_msgs} 条消息）",
            f"Token 预算：{budget:,}",
            f"使用率：{pct}%  [{bar}]",
        ]
        if last_call_tokens:
            lines.append(f"上次调用：{last_call_tokens:,} tokens（输入+输出）")
        lines.append(f"\n`/config budget_tokens <N>` 调整 token 上限")
        return CommandResult(success=True, output="\n".join(lines))
    except Exception as e:
        return CommandResult(success=False, output=f"context 查询失败: {e}")


async def _cmd_agents(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """显示所有 Agent 及其状态"""
    try:
        from orchestrator import orchestrator

        icons = {
            "ProductAgent":   "📝", "ArchitectAgent": "🏗️",
            "DevAgent":       "💻", "TestAgent":      "🧪",
            "ReviewAgent":    "🔍", "DeployAgent":    "🚀",
            "ChatAssistant":  "💬", "UEEditorAgent":  "🎮",
        }
        roles = {
            "ProductAgent":   "需求拆单 + 产品验收",
            "ArchitectAgent": "增量架构设计",
            "DevAgent":       "代码开发 + 自测",
            "TestAgent":      "5层质量测试",
            "ReviewAgent":    "代码审查",
            "DeployAgent":    "三环境部署",
            "ChatAssistant":  "AI 助手 + 全局工具",
            "UEEditorAgent":  "UE 蓝图/关卡生成",
        }

        lines = ["## 🤖 Agent 列表\n"]

        # 工单调度 Agent
        orch_agents = list(orchestrator.agents.items())
        if orch_agents:
            lines.append(f"### 工单 Agent（{len(orch_agents)} 个）\n")
            lines.append("| Agent | 角色 | 状态 | 完成 | 异常 |")
            lines.append("|-------|------|------|------|------|")
            for name, agent in orch_agents:
                status_info = orchestrator._agent_status.get(name, {})
                status = status_info.get("status", "idle")
                completed = status_info.get("completed_count", 0)
                errors = status_info.get("error_count", 0)
                icon = icons.get(name, "🤖")
                role = roles.get(name, name)
                status_label = "🔄 运行中" if status == "working" else "💤 空闲"
                lines.append(f"| {icon} {name} | {role} | {status_label} | {completed} | {errors} |")

            # 正在运行的工单详情
            working = [(n, orchestrator._agent_status.get(n, {}))
                       for n, _ in orch_agents
                       if orchestrator._agent_status.get(n, {}).get("status") == "working"]
            if working:
                lines.append("\n**正在执行：**")
                for name, info in working:
                    ticket = info.get("ticket_title", "")
                    action = info.get("action", "")
                    lines.append(f"- **{name}** → {ticket[:40]} `{action}`")

        # ChatAssistant
        try:
            factory = registered_agents().get("ChatAssistant")
            ca = orchestrator.agents.get("ChatAssistant") or (factory and factory())
            ca_actions = ca.list_actions() if ca is not None else []
            lines.append(f"\n### AI 助手\n")
            lines.append(f"- **💬 ChatAssistant** — {roles.get('ChatAssistant','')}  ·  {len(ca_actions)} 个工具")
        except Exception:
            pass

        # Skills 概览
        try:
            skill_loader = skill_catalog()
            all_skills = skill_loader.get_all_skills_status()
            enabled = [s for s in all_skills.values() if s.get("enabled")]
            lines.append(f"\n### Skills\n")
            lines.append(f"已加载 **{len(enabled)}** 个 Skill，`/skills` 查看详情")
        except Exception:
            pass

        return CommandResult(success=True, output="\n".join(lines))

    except Exception as e:
        return CommandResult(success=False, output=f"获取 Agent 列表失败: {e}")
