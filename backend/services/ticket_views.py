"""工单列表、看板和项目统计，由路由传入当前存储。"""
from ticket_stages import stage_is_complete, stage_is_failed, stage_is_ready, stage_is_running
import json

from models import STATUS_LABELS, BOARD_COLUMNS
from repositories import requirements, tickets, ticket_logs


def _classify_board_column(status: str, status_map: dict) -> str:
    """将任意工单状态（含 SOP fragments 派生的动态状态）归入看板 5 列之一，保证工单绝不在看板上消失。"""
    s = (status or "").strip()
    if s in status_map:
        return status_map[s]
    if s in ("cancelled", "waiting_subtasks"):
        return s
    if s in ("done", "completed"):
        return "done"
    if s == "todo":
        return "pending"
    if s == "packaged":
        return "in_review"
    if s in ("packaging_pending", "ue_content_pending"):
        return "in_progress"
    if s == "in_progress" or stage_is_running(s):
        return "in_progress"
    if s == "in_review" or stage_is_complete(s) or stage_is_ready(s):
        return "in_review"
    if stage_is_failed(s):
        return "blocked"
    return "in_progress"


async def list_tickets(store, project_id, status=None, module=None, requirement_id=None):
    """获取工单列表（支持筛选）"""
    rows = await tickets.list_with_counts(store, project_id, status=status, module=module, requirement_id=requirement_id)
    for t in rows:
        t["status_label"] = STATUS_LABELS.get(t["status"], t["status"])

        # 计算警告 / 错误标记（用于前端标题图标提示）
        has_error = t["status"] in ("testing_failed", "acceptance_rejected", "cancelled")
        has_warning = False
        if not has_error:
            # 从 result JSON 中检测测试警告（pass_rate < 100 但仍 passed）
            result_raw = t.get("result")
            if result_raw:
                try:
                    result_obj = json.loads(result_raw) if isinstance(result_raw, str) else result_raw
                    test_result = result_obj.get("test_result", {})
                    summary = test_result.get("summary", {}) if isinstance(test_result, dict) else {}
                    if isinstance(summary, dict):
                        pass_rate = summary.get("pass_rate", 100)
                        issues = summary.get("issues", [])
                        if pass_rate < 100 or issues:
                            has_warning = True
                except (TypeError, ValueError, AttributeError):
                    pass
        t["has_warning"] = has_warning
        t["has_error"] = has_error

    return {"tickets": rows, "total": len(rows)}


async def get_board(store, project_id, requirement_id=None):
    """获取看板数据（按状态分组）"""
    rows = await tickets.board_rows(store, project_id, requirement_id)

    status_map = {}
    for col_name, statuses in BOARD_COLUMNS.items():
        for st in statuses:
            status_map[st.value if hasattr(st, "value") else str(st)] = col_name

    board = {col_name: [] for col_name in BOARD_COLUMNS}
    for t in rows:
        st = t["status"]
        col = _classify_board_column(st, status_map)
        if col in board:
            board[col].append({
                **t,
                "status_label": STATUS_LABELS.get(st, st),
            })

    # 已取消的单独放
    board["cancelled"] = [
        {**t, "status_label": "已取消"}
        for t in rows
        if t["status"] == "cancelled"
    ]

    # Phase 4：waiting_subtasks 单独放（前端合并到 pending 列显示）
    # 附上子工单进度（total / done）用于看板卡片显示 ⏳ 1/3
    _done_statuses = {"testing_done", "deployed"}
    child_counts = {}
    for row in rows:
        parent = row.get("parent_ticket_id")
        if parent:
            counts = child_counts.setdefault(parent, [0, 0])
            counts[0] += 1
            counts[1] += row["status"] in _done_statuses
    waiting_list = []
    for row in rows:
        if row["status"] == "waiting_subtasks":
            total, done = child_counts.get(row["id"], (0, 0))
            waiting_list.append({**row, "status_label": "⏳ 等待子任务", "child_total": total, "child_done": done})
    board["waiting_subtasks"] = waiting_list

    return {"board": board}


async def get_board_by_module(store, project_id):
    """按模块分组视图"""
    rows = await tickets.board_rows(store, project_id)
    by_module = {}
    for t in rows:
        module = t["module"] or "other"
        if module not in by_module:
            by_module[module] = []
        t["status_label"] = STATUS_LABELS.get(t["status"], t["status"])
        by_module[module].append(t)

    return {"modules": by_module}


async def get_project_stats(store, project_id):
    """项目统计数据"""
    req_stats = await requirements.count_by_status(store, project_id)
    ticket_stats = await tickets.count_by_status(store, project_id)
    module_stats = await tickets.count_by_module(store, project_id)
    agent_stats = await ticket_logs.count_by_agent(store, project_id)
    total = sum(t["count"] for t in ticket_stats)
    completed = next((t["count"] for t in ticket_stats if t["status"] == "deployed"), 0)
    completion_rate = round(completed / total * 100, 1) if total > 0 else 0

    return {
        "total_tickets": total,
        "completed_tickets": completed,
        "completion_rate": completion_rate,
        "requirement_stats": {r["status"]: r["count"] for r in req_stats},
        "ticket_stats": {t["status"]: t["count"] for t in ticket_stats},
        "module_stats": {m["module"] or "other": m["count"] for m in module_stats},
        "agent_stats": {a["agent_type"]: a["count"] for a in agent_stats},
    }


async def graph(store, project_id, requirement_id=None):
    rows = await tickets.graph_rows(store, project_id, requirement_id)
    nodes = []
    edges = []
    ticket_map = {t["id"]: t for t in rows}

    for t in rows:
        nodes.append({
            "id": t["id"],
            "title": t["title"],
            "status": t["status"],
            "status_label": STATUS_LABELS.get(t["status"], t["status"]),
            "type": t.get("type", "feature"),
            "module": t.get("module", "other"),
            "priority": t.get("priority", 3),
            "assigned_agent": t.get("assigned_agent"),
            "parent_ticket_id": t.get("parent_ticket_id"),
            "estimated_hours": t.get("estimated_hours"),
        })

        # 父子关系边
        if t.get("parent_ticket_id") and t["parent_ticket_id"] in ticket_map:
            edges.append({
                "source": t["parent_ticket_id"],
                "target": t["id"],
                "type": "parent_child",
            })

        # 依赖关系边
        deps_json = t.get("dependencies", "[]")
        try:
            deps = json.loads(deps_json) if deps_json else []
        except (json.JSONDecodeError, TypeError):
            deps = []

        for dep_id in deps if isinstance(deps, list) else ():
            if isinstance(dep_id, str) and dep_id in ticket_map:
                edges.append({
                    "source": dep_id,
                    "target": t["id"],
                    "type": "dependency",
                })

    return {"nodes": nodes, "edges": edges}
