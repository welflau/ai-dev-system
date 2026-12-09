"""列出工单、Agent 和 CI 运行状态。"""
import database
from time_utils import elapsed_seconds
from typing import Optional

from repositories import task_activity
from services.commands import CommandResult
from runtime_facade import agent_runtime_statuses


async def _cmd_tasks(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """显示正在执行的工单和 Agent 状态。

    传了 project_id 就**只看这个项目**。原实现收了 project_id 却一条查询都没用它，
    于是在 TestFPS 的后台任务面板里会列出 jizhang 的 30 条 pending 工单
    （Setup Alembic / Setup React Router / …）和别的项目的 CI 构建 ——
    而末尾还印着一句「仅显示项目 xxx 内工单」，说的和做的正好相反。

    不传 project_id（全局聊天）时保持全局视图，那是它该有的语义。
    """

    try:
        # project_id 为空 = 全局视图；非空 = 只看本项目。
        # JOIN projects 取来源名，条件打在 t./b. 上。

        # 正在执行的工单（running / in_progress / director_*_in_progress）
        running_tickets = await task_activity.running_tickets(database.db, project_id)

        # 待执行的工单（pending / queued）
        pending_tickets = await task_activity.pending_tickets(database.db, project_id)

        # Agent 状态（从 agent_registry 获取）
        try:
            agents = agent_runtime_statuses()
        except Exception:
            agents = {}

        def elapsed(ts: str) -> str:
            try:
                secs = int(elapsed_seconds(ts))
                if secs < 60:   return f"{secs}s"
                if secs < 3600: return f"{secs//60}m{secs%60}s"
                return f"{secs//3600}h{(secs%3600)//60}m"
            except Exception:
                return "?"

        lines = ["## 🔄 任务状态\n"]

        # Agent 工作状态
        working_agents = {k: v for k, v in agents.items() if v.get("status") == "working"}
        if working_agents:
            lines.append(f"### ⚡ 工作中 Agent（{len(working_agents)}）")
            for name, info in working_agents.items():
                ticket_title = info.get("ticket_title", "")
                action = info.get("action", "")
                started = info.get("started_at", "")
                el = elapsed(started) if started else "?"
                lines.append(f"- **{name}** · {action} · {elapsed(started) if started else '?'}")
                if ticket_title:
                    lines.append(f"  工单：{ticket_title[:50]}")
            lines.append("")

        # 执行中工单
        if running_tickets:
            lines.append(f"### 🔄 执行中工单（{len(running_tickets)}）")
            lines.append("| 状态 | 工单 | Agent | 耗时 |")
            lines.append("|------|------|-------|------|")
            for t in running_tickets:
                el = elapsed(t.get("updated_at", ""))
                agent = t.get("assigned_agent") or "-"
                action = t.get("current_action") or ""
                title = (t.get("title") or "")[:40]
                status = t.get("status", "")
                action_str = f" · {action}" if action else ""
                lines.append(f"| {status} | {title} | {agent}{action_str} | {el} |")
            lines.append("")

        # 待执行工单
        if pending_tickets:
            lines.append(f"### ⏳ 待执行工单（{len(pending_tickets)}）")
            for t in pending_tickets:
                title = (t.get("title") or "")[:50]
                lines.append(f"- {title}")
            lines.append("")

        # CI 构建任务
        ci_builds = await task_activity.active_builds(database.db, project_id)

        if not running_tickets and not pending_tickets and not working_agents and not ci_builds:
            lines.append("✅ 当前无运行中任务\n")
            lines.append("> 进入项目查看工单详情，或提交新需求开始执行。")

        # 视图范围提示（现在这句是真的了：查询确实带了 project_id 条件）
        if project_id:
            lines.append(f"\n> 仅显示项目 `{project_id[:8]}` 内工单，全局状态见各项目面板")
        else:
            lines.append("\n> 全局视图：显示所有项目的工单与构建")

        def _source_fields(row: dict, kind: str) -> dict:
            pid = row.get("project_id") or ""
            name = (row.get("project_name") or "").strip()
            label = f"项目 {name}" if name else (f"项目 {pid[:8]}" if pid else "其他项目")
            return {
                "project_id": pid,
                "project_name": name,
                "session_key": f"project:{pid}" if pid else f"{kind}:unknown",
                "session_label": label,
                "created_at": row.get("created_at") or row.get("updated_at") or "",
            }

        # 构建结构化任务列表供前端分屏使用
        task_items = []
        for t in running_tickets:
            task_items.append({
                "id": t["id"], "type": "ticket",
                "title": (t.get("title") or "")[:60],
                "status": t.get("status", ""),
                "action": t.get("current_action", ""),
                "elapsed": elapsed(t.get("updated_at", "")),
                "agent": t.get("assigned_agent", ""),
                **_source_fields(t, "ticket"),
            })
        for t in pending_tickets:
            task_items.append({
                "id": t["id"], "type": "ticket",
                "title": (t.get("title") or "")[:60],
                "status": t.get("status", ""),
                "action": "", "elapsed": "", "agent": "",
                **_source_fields(t, "ticket"),
            })
        for b in ci_builds:
            task_items.append({
                "id": b["id"], "type": "ci_build",
                "title": f"CI: {b.get('build_type','build')}",
                "status": b.get("status", ""),
                "action": b.get("build_type", ""),
                "elapsed": elapsed(b.get("created_at", "")),
                "agent": "CI Pipeline",
                "log_tail": b.get("raw_output_tail", ""),
                **_source_fields(b, "ci"),
            })

        return CommandResult(
            success=True,
            output="\n".join(lines),
            data={"type": "tasks_panel", "tasks": task_items},
        )

    except Exception as e:
        return CommandResult(success=False, output=f"获取任务状态失败: {e}")
