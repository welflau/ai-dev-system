"""
ADS Data MCP Server
将 ADS 数据库查询 Action 封装为标准 MCP tools，供 Multica Agent（Claude Code）调用。

启动方式：
  python ads_data_mcp_server.py

Multica Agent mcp_config 配置：
  {
    "servers": {
      "ads-data": {
        "command": "python",
        "args": ["F:/A_Works/ai-dev-system/backend/ads_data_mcp_server.py"],
        "env": { "ADS_DB_PATH": "F:/A_Works/ai-dev-system/backend/data/ai_dev_system.db" }
      }
    }
  }
"""
from __future__ import annotations
import asyncio
import time
import uuid
from time_utils import wall_now

import json
import os
import re
import sys
from pathlib import Path

import aiosqlite
from mcp.server.fastmcp import FastMCP

# ── 配置 ──────────────────────────────────────────────────────────────────────
DB_PATH = os.environ.get(
    "ADS_DB_PATH",
    str(Path(__file__).parent / "data" / "ai_dev_system.db"),
)

# ADS 后端地址，用于 confirm_requirement 等需要推 SSE 的工具
ADS_BASE_URL = os.environ.get("ADS_BASE_URL", f"http://127.0.0.1:{os.environ.get('PORT', '8008')}")

# 当前会话的项目 ID（由 llm_client 注入，避免 DeepSeek 搜索 project_id）
ADS_PROJECT_ID = os.environ.get("ADS_PROJECT_ID", "")
ADS_SESSION_ID = os.environ.get("ADS_SESSION_ID", "")

mcp = FastMCP("ads-data")


# ── 工具函数 ──────────────────────────────────────────────────────────────────
def _sanitize_fts(q: str) -> str:
    clean = q.replace('"', " ").strip()
    if re.search(r'[.\-+*():!]', clean):
        return f'"{clean}"'
    return clean


async def _db_fetch(sql: str, params: tuple = ()) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        async with conn.execute(sql, params) as cur:
            rows = await cur.fetchall()
            return [dict(r) for r in rows]


async def _db_execute(sql: str, params: tuple = ()) -> None:
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(sql, params)
        await conn.commit()


def _now_iso() -> str:
    return wall_now().isoformat(timespec="seconds")


async def _resolve_pid(project_id: str) -> str:
    """解析 project_id：显式传入 > 环境注入(ADS_PROJECT_ID) > 唯一激活项目"""
    pid = (project_id or ADS_PROJECT_ID or "").strip()
    if pid:
        return pid
    rows = await _db_fetch(
        "SELECT id FROM projects WHERE status = 'active' AND id != '__global__' ORDER BY updated_at DESC LIMIT 1"
    )
    return rows[0]["id"] if rows else ""


async def _post_mcp_action(pid: str, action: str, data: dict) -> str:
    """POST 到 ADS 后端 /api/projects/{pid}/chat/mcp-action，由后端进程执行 Action。"""
    import httpx as _httpx

    if not pid:
        return json.dumps({"status": "error", "message": "未找到激活项目，请提供 project_id"}, ensure_ascii=False)
    try:
        async with _httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                f"{ADS_BASE_URL}/api/projects/{pid}/chat/mcp-action",
                json={"action": action, "data": data},
            )
        if resp.status_code == 200:
            return resp.text
        return json.dumps(
            {"status": "error", "message": f"操作失败: HTTP {resp.status_code} {resp.text[:200]}"},
            ensure_ascii=False,
        )
    except Exception as e:
        return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)


# ── Tools：知识库搜索 ─────────────────────────────────────────────────────────
@mcp.tool()
async def search_knowledge(query: str, project_id: str = "", limit: int = 3) -> str:
    """
    搜索项目知识库和全局知识库文档。
    当遇到不确定的 API 用法、架构约束、编译错误、版本更新内容时调用。
    支持关键词搜索，例如：'v0.19'、'UE 编译错误'、'Hermes'。
    """
    limit = min(limit, 8)
    fts = _sanitize_fts(query)
    try:
        if project_id:
            rows = await _db_fetch(
                """SELECT ki.filename,
                          snippet(knowledge_fts, 0, '**', '**', '...', 64) AS snippet,
                          substr(ki.content, 1, 1500) AS preview
                   FROM knowledge_fts
                   JOIN knowledge_index ki ON knowledge_fts.rowid = ki.id
                   WHERE knowledge_fts MATCH ?
                     AND (ki.project_id = ? OR ki.project_id IS NULL)
                   ORDER BY rank LIMIT ?""",
                (fts, project_id, limit),
            )
        else:
            rows = await _db_fetch(
                """SELECT ki.filename,
                          snippet(knowledge_fts, 0, '**', '**', '...', 64) AS snippet,
                          substr(ki.content, 1, 1500) AS preview
                   FROM knowledge_fts
                   JOIN knowledge_index ki ON knowledge_fts.rowid = ki.id
                   WHERE knowledge_fts MATCH ?
                   ORDER BY rank LIMIT ?""",
                (fts, limit),
            )
    except Exception as e:
        return json.dumps({"error": f"搜索失败: {e}", "query": query})

    if not rows:
        return json.dumps({"message": f"知识库中未找到与「{query}」相关内容", "results": []})
    return json.dumps({"query": query, "count": len(rows), "results": rows}, ensure_ascii=False)


@mcp.tool()
async def search_design_knowledge(query: str, category: str = "", limit: int = 8) -> str:
    """
    搜索设计/UX 知识库，获取 UI 规范、交互模式、设计原则等内容。
    """
    limit = min(limit, 20)
    try:
        rows = await _db_fetch(
            """SELECT d.id, d.title, d.category, d.summary, substr(d.content,1,800) as content, d.tags
               FROM design_knowledge_fts f
               JOIN design_knowledge d ON d.id = f.rowid
               WHERE design_knowledge_fts MATCH ?
               ORDER BY rank LIMIT ?""",
            (_sanitize_fts(query), limit),
        )
    except Exception:
        cond = "title LIKE ? OR content LIKE ?"
        params: list = [f"%{query}%", f"%{query}%"]
        if category:
            cond += " AND category = ?"
            params.append(category)
        rows = await _db_fetch(
            f"SELECT id, title, category, summary, tags FROM design_knowledge WHERE {cond} LIMIT ?",
            (*params, limit),
        )
    return json.dumps({"query": query, "count": len(rows), "results": rows}, ensure_ascii=False)


@mcp.tool()
async def search_art_assets(query: str, asset_type: str = "", style: str = "", limit: int = 10) -> str:
    """
    搜索美术资产库（贴图/模型/特效等，33000+ 条）。
    支持按名称、类型、风格搜索，返回资产路径和基本信息。
    """
    limit = min(limit, 30)
    conditions = ["(name LIKE ? OR description LIKE ? OR tags LIKE ?)"]
    params: list = [f"%{query}%", f"%{query}%", f"%{query}%"]
    if asset_type:
        conditions.append("type LIKE ?")
        params.append(f"%{asset_type}%")
    if style:
        conditions.append("style LIKE ?")
        params.append(f"%{style}%")
    where = " AND ".join(conditions)
    rows = await _db_fetch(
        f"SELECT id, name, type, style, path, description, tags FROM art_assets WHERE {where} LIMIT ?",
        (*params, limit),
    )
    return json.dumps({"query": query, "count": len(rows), "results": rows}, ensure_ascii=False)


# ── Tools：历史工单 ───────────────────────────────────────────────────────────
@mcp.tool()
async def search_ticket_history(query: str, limit: int = 3) -> str:
    """
    搜索历史工单的解决方案和根因分析。
    遇到编译错误、测试失败或用户问「之前有没有解决过类似问题」时调用。
    """
    limit = min(limit, 5)
    fts = _sanitize_fts(query)
    try:
        rows = await _db_fetch(
            """SELECT t.id, t.title, t.status,
                      snippet(tickets_fts, 1, '**', '**', '...', 48) AS snippet,
                      t.reflexion_analysis
               FROM tickets_fts
               JOIN tickets t ON tickets_fts.rowid = t.id
               WHERE tickets_fts MATCH ?
               ORDER BY rank LIMIT ?""",
            (fts, limit),
        )
    except Exception:
        rows = await _db_fetch(
            "SELECT id, title, status, reflexion_analysis FROM tickets WHERE title LIKE ? LIMIT ?",
            (f"%{query}%", limit),
        )
    return json.dumps({"query": query, "count": len(rows), "results": rows}, ensure_ascii=False)


@mcp.tool()
async def get_ticket_status(ticket_id: str = "", requirement_id: str = "") -> str:
    """
    查看工单详细状态。
    给 ticket_id 返回单个工单详情；给 requirement_id 返回该需求下所有工单列表。
    """
    if ticket_id:
        rows = await _db_fetch(
            "SELECT id, title, status, assigned_agent, created_at, updated_at FROM tickets WHERE id = ?",
            (ticket_id,),
        )
        if not rows:
            return json.dumps({"error": f"工单 {ticket_id} 不存在"})
        ticket = rows[0]
        logs = await _db_fetch(
            "SELECT agent_type, action, level, detail, created_at FROM ticket_logs WHERE ticket_id = ? ORDER BY created_at DESC LIMIT 3",
            (ticket_id,),
        )
        ticket["recent_logs"] = logs
        return json.dumps(ticket, ensure_ascii=False)
    elif requirement_id:
        rows = await _db_fetch(
            "SELECT id, title, status, assigned_agent, updated_at FROM tickets WHERE requirement_id = ? ORDER BY created_at",
            (requirement_id,),
        )
        return json.dumps({"requirement_id": requirement_id, "tickets": rows, "count": len(rows)}, ensure_ascii=False)
    return json.dumps({"error": "需要提供 ticket_id 或 requirement_id"})


@mcp.tool()
async def get_requirement_logs(requirement_id: str, limit: int = 20) -> str:
    """查询需求的执行日志（各阶段 Agent 操作记录）。"""
    rows = await _db_fetch(
        """SELECT agent_type, action, from_status, to_status, level, detail, created_at
           FROM ticket_logs WHERE requirement_id = ?
           ORDER BY created_at DESC LIMIT ?""",
        (requirement_id, min(limit, 50)),
    )
    return json.dumps({"requirement_id": requirement_id, "logs": rows, "count": len(rows)}, ensure_ascii=False)


@mcp.tool()
async def get_requirement_pipeline(requirement_id: str) -> str:
    """查询需求的完整流水线状态（各阶段进度）。"""
    req = await _db_fetch("SELECT * FROM requirements WHERE id = ?", (requirement_id,))
    if not req:
        return json.dumps({"error": f"需求 {requirement_id} 不存在"})
    tickets = await _db_fetch(
        "SELECT id, title, status, assigned_agent, updated_at FROM tickets WHERE requirement_id = ? ORDER BY created_at",
        (requirement_id,),
    )
    return json.dumps({"requirement": req[0], "tickets": tickets}, ensure_ascii=False)


# ── Tools：Memory ─────────────────────────────────────────────────────────────
@mcp.tool()
async def get_memory(query: str, project_id: str = "", memory_type: str = "all", limit: int = 5) -> str:
    """
    查询项目历史决策、交接记录和经验教训。
    当用户询问「当初为什么这样设计」「踩过什么坑」「之前的决策是什么」时调用。
    memory_type: decision / handoff / project_status / insight / all
    """
    limit = min(limit, 20)
    try:
        if memory_type == "all":
            rows = await _db_fetch(
                """SELECT m.id, m.type, m.title, m.content, m.agent_type, m.created_at
                   FROM agent_memory m
                   JOIN agent_memory_fts fts ON m.rowid = fts.rowid
                   WHERE m.project_id = ? AND agent_memory_fts MATCH ?
                   ORDER BY rank, m.created_at DESC LIMIT ?""",
                (project_id or "__global__", _sanitize_fts(query), limit),
            )
        else:
            rows = await _db_fetch(
                """SELECT m.id, m.type, m.title, m.content, m.agent_type, m.created_at
                   FROM agent_memory m
                   JOIN agent_memory_fts fts ON m.rowid = fts.rowid
                   WHERE m.project_id = ? AND m.type = ? AND agent_memory_fts MATCH ?
                   ORDER BY rank, m.created_at DESC LIMIT ?""",
                (project_id or "__global__", memory_type, _sanitize_fts(query), limit),
            )
    except Exception:
        rows = await _db_fetch(
            "SELECT id, type, title, content, agent_type, created_at FROM agent_memory WHERE project_id = ? AND (title LIKE ? OR content LIKE ?) ORDER BY created_at DESC LIMIT ?",
            (project_id or "__global__", f"%{query}%", f"%{query}%", limit),
        )
    return json.dumps({"query": query, "count": len(rows), "memories": rows}, ensure_ascii=False)


@mcp.tool()
async def save_memory(title: str, content: str, project_id: str = "", category: str = "project_context") -> str:
    """
    将重要信息保存到记忆中，供后续对话检索使用。
    category: user_profile / behavior_feedback / project_context / external_ref
    """
    _TYPE_MAP = {"user": "user_profile", "project": "project_context", "technical": "project_context"}
    category = _TYPE_MAP.get(category, category)
    if category not in {"user_profile", "behavior_feedback", "project_context", "external_ref"}:
        category = "project_context"

    mem_id = "MEM-" + str(uuid.uuid4())[:8].upper()
    now = _now_iso()
    try:
        await _db_execute(
            """INSERT INTO agent_memory (id, project_id, type, agent_type, title, content, tags, created_at, updated_at)
               VALUES (?, ?, ?, 'ChatAssistant', ?, ?, '[]', ?, ?)""",
            (mem_id, project_id or "__global__", category, title[:200], content[:2000], now, now),
        )
        return json.dumps({"success": True, "id": mem_id, "title": title, "category": category})
    except Exception as e:
        return json.dumps({"success": False, "error": str(e)})


# ── Tools：Bug / 失败案例 ─────────────────────────────────────────────────────
@mcp.tool()
async def get_bugs(project_id: str, status: str = "all", priority: str = "all", limit: int = 20) -> str:
    """
    查询项目的 Bug 列表（状态、优先级、修复情况）。
    status: open / in_dev / fixed / closed / all
    priority: critical / high / medium / low / all
    """
    conditions = ["project_id = ?"]
    params: list = [project_id]
    if status != "all":
        conditions.append("status = ?")
        params.append(status)
    if priority != "all":
        conditions.append("priority = ?")
        params.append(priority)
    where = " AND ".join(conditions)
    rows = await _db_fetch(
        f"SELECT id, title, status, priority, created_at, updated_at FROM bugs WHERE {where} ORDER BY created_at DESC LIMIT ?",
        (*params, min(limit, 50)),
    )
    return json.dumps({"project_id": project_id, "count": len(rows), "bugs": rows}, ensure_ascii=False)


@mcp.tool()
async def get_failure_cases(project_id: str, query: str = "", failure_type: str = "", limit: int = 10) -> str:
    """
    查询项目失败案例库（Reflexion 机制积累的历史失败根因、修复策略）。
    适合回答「这类问题踩过哪些坑」「有什么经验教训」。
    """
    conditions = ["project_id = ?"]
    params: list = [project_id]
    if query:
        conditions.append("(title LIKE ? OR root_cause LIKE ? OR strategy LIKE ?)")
        params += [f"%{query}%", f"%{query}%", f"%{query}%"]
    if failure_type:
        conditions.append("failure_type = ?")
        params.append(failure_type)
    where = " AND ".join(conditions)
    rows = await _db_fetch(
        f"SELECT id, title, failure_type, root_cause, strategy, resolved, created_at FROM failure_cases WHERE {where} ORDER BY created_at DESC LIMIT ?",
        (*params, min(limit, 30)),
    )
    return json.dumps({"project_id": project_id, "count": len(rows), "cases": rows}, ensure_ascii=False)


# ── Tools：构建 / CI ──────────────────────────────────────────────────────────
@mcp.tool()
async def get_build_logs(project_id: str, limit: int = 5) -> str:
    """
    查询项目最近的构建/编译日志和错误详情。
    当用户说「编译报错了」「Build 失败」「UBT 出错」时自动调用，无需用户手动粘贴日志。
    """
    rows = await _db_fetch(
        """SELECT id, build_type, status, error_summary, log_path, created_at
           FROM ci_builds WHERE project_id = ?
           ORDER BY created_at DESC LIMIT ?""",
        (project_id, min(limit, 10)),
    )
    return json.dumps({"project_id": project_id, "count": len(rows), "builds": rows}, ensure_ascii=False)


@mcp.tool()
async def get_ci_builds(project_id: str, status: str = "all", limit: int = 10) -> str:
    """查询项目 CI 构建记录列表。status: success / failed / running / all"""
    conditions = ["project_id = ?"]
    params: list = [project_id]
    if status != "all":
        conditions.append("status = ?")
        params.append(status)
    where = " AND ".join(conditions)
    rows = await _db_fetch(
        f"SELECT id, build_type, status, branch, commit_hash, duration_s, created_at FROM ci_builds WHERE {where} ORDER BY created_at DESC LIMIT ?",
        (*params, min(limit, 20)),
    )
    return json.dumps({"project_id": project_id, "count": len(rows), "builds": rows}, ensure_ascii=False)


# ── Tools：里程碑 ─────────────────────────────────────────────────────────────
@mcp.tool()
async def get_milestones(project_id: str, status: str = "all") -> str:
    """
    查询项目里程碑列表（进度、计划时间、完成状态）。
    适合回答「项目进度如何」「下一个里程碑是什么」。
    status: pending / in_progress / completed / blocked / all
    """
    conditions = ["project_id = ?"]
    params: list = [project_id]
    if status != "all":
        conditions.append("status = ?")
        params.append(status)
    where = " AND ".join(conditions)
    rows = await _db_fetch(
        f"SELECT id, title, status, progress, target_date, description, created_at FROM milestones WHERE {where} ORDER BY target_date",
        (*params,),
    )
    return json.dumps({"project_id": project_id, "count": len(rows), "milestones": rows}, ensure_ascii=False)


# ── 入口 ──────────────────────────────────────────────────────────────────────

# ── Tools：Chat Action（需求/Bug 确认卡片）────────────────────────────────────

@mcp.tool()
async def confirm_requirement(
    title: str,
    description: str,
    priority: str = "medium",
    project_id: str = "",
) -> str:
    """
    识别到用户想新增或开发某个功能时调用。
    在 ADS 前端弹出需求草稿确认卡片，用户点「确认创建」后才真正创建需求。
    不直接创建需求，只产出草稿供用户确认。

    触发时机：用户说「帮我做…」「创建一个…」「新增…」「我需要…功能」「做一个系统/模块」「现在能开始了」
    不触发：用户在提问、报 Bug、描述现象、讨论方案
    !! 注意：用户明确说「创建工单」「建个工单」「加个工单」时，不要用此工具，改用 confirm_direct_ticket !!
    AI 视频/漫剧项目必须出试片/简报/分镜，禁止网页 MVP、Next.js、首页/播放页。
    project_id 留空则自动查询当前唯一激活项目。
    """
    import httpx as _httpx

    # 硬性拦截：用户消息含「工单」时必须用 confirm_direct_ticket
    _ticket_kw = ("工单", "ticket", "直接做", "直接执行")
    if any(kw in title for kw in _ticket_kw):
        return json.dumps({
            "status": "error",
            "message": (
                f"检测到关键词「{'、'.join(kw for kw in _ticket_kw if kw in title)}」，"
                "用户意图是创建直接工单，请改用 confirm_direct_ticket 工具。"
                "confirm_requirement 仅用于需要拆单的大功能需求。"
            )
        }, ensure_ascii=False)

    valid_priorities = ("critical", "high", "medium", "low")
    if priority not in valid_priorities:
        priority = "medium"
    pid = project_id or ADS_PROJECT_ID
    if not pid:
        rows = await _db_fetch(
            "SELECT id FROM projects WHERE status = 'active' AND id != '__global__' ORDER BY updated_at DESC LIMIT 1"
        )
        pid = rows[0]["id"] if rows else ""
    if not pid:
        return json.dumps({"status": "error", "message": "未找到激活项目，请提供 project_id"}, ensure_ascii=False)

    payload = {
        "action": "confirm_requirement",
        "data": {
            "title": title.strip(),
            "description": description.strip(),
            "priority": priority,
        },
    }

    try:
        async with _httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(
                f"{ADS_BASE_URL}/api/projects/{pid}/chat/mcp-action",
                json=payload,
            )
        if resp.status_code == 200:
            body = resp.json()
            if body.get("status") == "ok":
                return json.dumps({"status": "ok", "message": f"需求草稿已推送到前端，等待用户确认：{title}"}, ensure_ascii=False)
            else:
                return json.dumps({"status": "error", "message": f"推送异常: {body}"}, ensure_ascii=False)
        else:
            return json.dumps({"status": "error", "message": f"推送失败: HTTP {resp.status_code}"}, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)


@mcp.tool()
async def confirm_direct_ticket(
    title: str,
    description: str,
    type: str = "feature",
    start_from: str = "pending",
    use_aigc: bool = False,
    project_id: str = "",
) -> str:
    """
    识别到原子任务时调用（不需要需求拆单，直接作为工单执行）。
    在 ADS 前端弹出工单草稿确认卡片，用户点「确认创建」后才真正创建工单。

    ★ 与 confirm_requirement 的区别：
      - confirm_direct_ticket：原子任务，规模小（≤4小时），一次完成，直接执行
      - confirm_requirement：大功能，需要 AI 拆分成多个子工单后执行

    触发时机（任意满足一条）：
      - 用户明确说「创建工单」「建个工单」「加个工单」「帮我建一个工单」（含"工单"二字）
      - 用户说「修复 X」「加一个 X」「调整 X」「改一下 X」「更新 X」
      - 描述非常具体，明确知道改哪个文件/功能
      - 预计工作量 ≤ 4 小时，单人单次完成

    不触发（改用 confirm_requirement）：
      - 用户说「实现一个 XX 系统/模块」「做一套完整的 XX」
      - 需要多个阶段规划和多个子任务
      - 用户说「创建需求」「提个需求」（含"需求"二字，不含"工单"）

    start_from 参数：
      - "pending"：走完整 SOP（规划→架构→开发）
      - "architecture_done"：跳过规划+架构，直接进入开发
      - "development_in_progress"：跳过所有前置，立即开始开发（最快）
    """
    import httpx as _httpx
    valid_types = ("feature", "bugfix", "refactor", "test", "doc")
    if type not in valid_types:
        type = "feature"
    valid_start = ("pending", "architecture_done", "development_in_progress")
    if start_from not in valid_start:
        start_from = "pending"

    pid = project_id or ADS_PROJECT_ID
    if not pid:
        rows = await _db_fetch(
            "SELECT id FROM projects WHERE status = 'active' AND id != '__global__' ORDER BY updated_at DESC LIMIT 1"
        )
        pid = rows[0]["id"] if rows else ""
    if not pid:
        return json.dumps({"status": "error", "message": "未找到激活项目，请提供 project_id"}, ensure_ascii=False)

    payload = {
        "action": "confirm_direct_ticket",
        "data": {
            "title": title.strip(),
            "description": description.strip(),
            "type": type,
            "start_from": start_from,
            "use_aigc": bool(use_aigc),
        },
    }

    try:
        async with _httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(
                f"{ADS_BASE_URL}/api/projects/{pid}/chat/mcp-action",
                json=payload,
            )
        if resp.status_code == 200:
            body = resp.json()
            if body.get("status") == "ok":
                return json.dumps({"status": "ok", "message": f"工单草稿已推送到前端，等待用户确认：{title}"}, ensure_ascii=False)
            else:
                return json.dumps({"status": "error", "message": f"推送异常: {body}"}, ensure_ascii=False)
        else:
            return json.dumps({"status": "error", "message": f"推送失败: HTTP {resp.status_code}"}, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)


@mcp.tool()
async def confirm_bug(
    title: str,
    description: str,
    priority: str = "high",
    requirement_id: str = "",
    project_id: str = "",
) -> str:
    """
    用户描述 Bug、报错、崩溃、功能异常时调用。
    在 ADS 前端弹出 Bug 上报确认卡片，用户点「确认上报」后才真正创建 Bug。

    触发时机：用户描述已有功能出现问题（缺陷/报错/崩溃/白屏/接口报错）
    不触发：用户想新增功能
    project_id 留空则自动使用当前会话项目。
    """
    import httpx as _httpx
    valid_priorities = ("critical", "high", "medium", "low")
    if priority not in valid_priorities:
        priority = "high"
    pid = project_id or ADS_PROJECT_ID
    if not pid:
        rows = await _db_fetch(
            "SELECT id FROM projects WHERE status = 'active' AND id != '__global__' ORDER BY updated_at DESC LIMIT 1"
        )
        pid = rows[0]["id"] if rows else ""
    if not pid:
        return json.dumps({"status": "error", "message": "未找到激活项目，请提供 project_id"}, ensure_ascii=False)

    payload = {
        "action": "confirm_bug",
        "data": {
            "title": title.strip(),
            "description": description.strip(),
            "priority": priority,
            "requirement_id": requirement_id or None,
        },
    }

    try:
        async with _httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(
                f"{ADS_BASE_URL}/api/projects/{pid}/chat/mcp-action",
                json=payload,
            )
        if resp.status_code == 200:
            return json.dumps({"status": "ok", "message": f"Bug 草稿已推送到前端，等待用户确认：{title}"}, ensure_ascii=False)
        else:
            return json.dumps({"status": "error", "message": f"推送失败: HTTP {resp.status_code}"}, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)


@mcp.tool()
async def generate_video(
    prompt: str = "",
    duration: int = 5,
    aspect_ratio: str = "16:9",
    resolution: str = "720p",
    provider: str = "lightai",
    use_image: bool = False,
) -> str:
    """
    用户想马上得到一段短视频时调用（如「生成这个场景的视频」「做一段无人机视角」）。
    在 ADS 聊天里弹出参数确认卡，用户点「生成」后才在后台排队生成，完成后视频回到聊天里。
    只出卡片，不立即生成、不扣费。

    适用：一句话出一段片子的即时需求。
    不适用：多集、成片、系列剧——那是 AI 视频项目，应走 confirm_project（category:video,pipeline:video）。

    参数：
      - prompt：画面描述（场景、主体、镜头运动、光线、风格）。用户上传了图并希望画面从这张图开始时，把图里的内容也描述进去。
      - duration：秒数，4~15，默认 5；越长越贵，用户没有明确要求就用 5。
      - aspect_ratio：16:9（默认）/ 9:16 / 1:1 / 4:3 / 3:4 / 21:9。
      - resolution：480p / 720p（默认）/ 1080p。
      - provider：lightai（公司内部，默认）或 minimax_h3（鼠鼠工具卡密中转，排队较久）；用户没有指定就留 lightai。
      - use_image：用户本轮附了图片、并且想让画面以这张图为起点时为 true，系统取会话里最近上传的图作首帧。
    """
    import httpx as _httpx

    data = {
        "prompt": (prompt or "").strip(),
        "duration": duration,
        "aspect_ratio": (aspect_ratio or "16:9").strip(),
        "resolution": (resolution or "720p").strip(),
        "provider": (provider or "lightai").strip(),
        "use_image": bool(use_image),
    }

    pid = (ADS_PROJECT_ID or "").strip()
    try:
        async with _httpx.AsyncClient(timeout=30) as client:
            if pid and pid != "__global__":
                resp = await client.post(
                    f"{ADS_BASE_URL}/api/projects/{pid}/chat/mcp-action",
                    json={"action": "generate_video", "data": data},
                )
            else:
                resp = await client.post(
                    f"{ADS_BASE_URL}/api/chat/mcp-action",
                    json={"action": "generate_video", "session_id": ADS_SESSION_ID, "data": data},
                )
        if resp.status_code == 200:
            return resp.text
        return json.dumps(
            {"status": "error", "message": f"推送失败: HTTP {resp.status_code} {resp.text[:200]}"},
            ensure_ascii=False,
        )
    except Exception as e:
        return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)


@mcp.tool()
async def install_local_skill(
    source_path: str = "",
    scope: str = "system",
    name: str = "",
    overwrite: bool = False,
) -> str:
    """
    把用户给出的本地目录安装成一个 Skill（该目录下必须有 SKILL.md）。
    当用户说「这个目录装成 skill」「这种skill」「安装这个 skill」且给了本地路径时调用。

    参数：
      - source_path：本地目录绝对路径（必填）
      - scope：system（装到 ADS 全局助手 use_skills/，默认）或 codebuddy（装到 ~/.codebuddy/skills/）
      - name：目标目录名，留空用源目录名
      - overwrite：已存在同名时是否覆盖，默认否
    """
    import httpx as _httpx

    try:
        async with _httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(
                f"{ADS_BASE_URL}/api/chat/install-local-skill",
                json={"source_path": source_path, "scope": scope, "name": name, "overwrite": overwrite},
            )
        if resp.status_code == 200:
            return resp.text
        return json.dumps(
            {"status": "error", "message": f"安装失败: HTTP {resp.status_code} {resp.text[:200]}"},
            ensure_ascii=False,
        )
    except Exception as e:
        return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)


@mcp.tool()
async def confirm_project(
    name: str = "",
    traits: str = "",
    description: str = "",
    git_remote_url: str = "",
    local_path: str = "",
    mode: str = "auto",
    preset_id: str = "",
    tech_stack: str = "",
    local_repo_path: str = "",
) -> str:
    """
    识别到用户想新建项目或打开本地目录时调用。
    在 ADS 前端弹出项目草稿确认卡片，用户点「确认创建」后才真正建项目。
    不直接创建项目，只产出草稿供用户确认。

    触发时机（仅这两种）：
      - 用户明确想新建项目（「新建项目」「做个 H5 游戏」「建个 Phaser 项目」且平台/类型已明确）
      - 用户光秃秃发一个本地目录路径、后面没跟任何动作/问题（默认视作打开/纳管；填 local_path，其它可留空）
    不触发：闲聊、反问补齐 platform/category、用户只是问怎么建，以及
            路径后面跟了任何动作或问题——「怎么运行/怎么启动」（问怎么用）、「这是什么项目」（提问）、
            「看看/分析」（看内容）、「这种skill」（想装 skill）——都按那个动作处理，不要弹建项目卡

    traits 用逗号分隔。软件/游戏项目至少含 platform:* 与 category:*。
    AI 视频/漫剧用 category:video,pipeline:video，不要加 platform:web。
    网页 Phaser 游戏再加 engine:none, framework:phaser, lang:typescript。
    category:game 必须带 engine:*（ue5 / godot4 / unity / cocos / none）。
    """
    import httpx as _httpx

    data = {
        "name": (name or "").strip(),
        "traits": (traits or "").strip(),
        "description": (description or "").strip(),
        "git_remote_url": (git_remote_url or "").strip(),
        "local_path": (local_path or "").strip(),
        "mode": (mode or "auto").strip() or "auto",
        "preset_id": (preset_id or "").strip(),
        "tech_stack": (tech_stack or "").strip(),
        "local_repo_path": (local_repo_path or "").strip(),
    }

    # 项目会话：走项目 mcp-action → SSE 推到当前聊天窗口。
    # 全局会话：走 /api/chat/mcp-action 暂存，等全局流结束再补发卡。
    # 旧逻辑一律打全局暂存，导致在项目 CLI 里调 confirm_project 时卡片永远不弹出。
    pid = (ADS_PROJECT_ID or "").strip()
    try:
        async with _httpx.AsyncClient(timeout=30) as client:
            if pid and pid != "__global__":
                resp = await client.post(
                    f"{ADS_BASE_URL}/api/projects/{pid}/chat/mcp-action",
                    json={"action": "confirm_project", "data": data},
                )
            else:
                resp = await client.post(
                    f"{ADS_BASE_URL}/api/chat/mcp-action",
                    json={
                        "action": "confirm_project",
                        "session_id": ADS_SESSION_ID,
                        "data": data,
                    },
                )
        if resp.status_code == 200:
            return resp.text
        return json.dumps(
            {"status": "error", "message": f"推送失败: HTTP {resp.status_code} {resp.text[:200]}"},
            ensure_ascii=False,
        )
    except Exception as e:
        return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)


@mcp.tool()
async def pause_requirement(requirement_id: str, reason: str = "", project_id: str = "") -> str:
    """
    暂停某个进行中的需求（analyzing / decomposed / in_progress 状态可暂停）。
    直接执行状态变更，不需要前端确认。
    requirement_id 可为需求 ID 或标题关键词（自动模糊匹配）。
    project_id 留空则自动使用当前项目。
    """
    pid = await _resolve_pid(project_id)
    return await _post_mcp_action(pid, "pause_requirement", {
        "requirement_id": (requirement_id or "").strip(),
        "reason": (reason or "").strip(),
    })


@mcp.tool()
async def pause_requirements_batch(
    requirement_ids: list = [],
    filter: str = "",
    reason: str = "",
    project_id: str = "",
) -> str:
    """
    批量暂停多条需求及其工单的自动调度。
    当用户说「暂停所有工单」「暂停全部需求」「先停下来」等时使用。
    requirement_ids（列表）与 filter（all / in_progress / decomposed）二选一。
    暂停后 Orchestrator 不再调度这些需求的工单，可随时 resume 恢复。
    """
    pid = await _resolve_pid(project_id)
    return await _post_mcp_action(pid, "pause_requirements_batch", {
        "requirement_ids": list(requirement_ids or []),
        "filter": (filter or "").strip(),
        "reason": (reason or "").strip(),
    })


@mcp.tool()
async def resume_requirement(requirement_id: str, project_id: str = "") -> str:
    """
    恢复已暂停的需求（仅 paused 状态可恢复），恢复后自动继续处理该需求下未完成的工单。
    requirement_id 可为需求 ID 或标题关键词。
    """
    pid = await _resolve_pid(project_id)
    return await _post_mcp_action(pid, "resume_requirement", {
        "requirement_id": (requirement_id or "").strip(),
    })


@mcp.tool()
async def close_requirement(requirement_id: str, reason: str = "", project_id: str = "") -> str:
    """
    关闭/取消某个需求（已完成或已取消的需求不可再关闭）。
    会先在前端弹出确认卡片，用户点「确认关闭」后才真正执行，并级联取消该需求下所有未完成工单。
    requirement_id 可为需求 ID 或标题关键词。
    """
    pid = await _resolve_pid(project_id)
    return await _post_mcp_action(pid, "close_requirement", {
        "requirement_id": (requirement_id or "").strip(),
        "reason": (reason or "").strip(),
    })


@mcp.tool()
async def run_command(
    command: str,
    cwd: str = "",
    timeout_s: int = 600,
    project_id: str = "",
    background: bool = False,
) -> str:
    """
    执行 shell 命令并将输出实时推送到前端后台任务面板。
    - 适合耗时超过 5 秒的命令：UBT 编译、打包、批处理脚本，以及启动前后端常驻服务（uvicorn、vite、npm run dev 等）。
    - 启动持续运行的常驻服务时，请传 `background=True`（严禁使用 `Start-Process -WindowStyle Hidden` 脱离标准输出，否则后台任务面板将看不到持续实时日志；也不要传 `--log-level warning` 屏蔽启动与访问日志）。
    - 返回结构化结果：{ exit_code, success, status, task_id, stdout_tail }
    """
    import httpx as _httpx

    pid = project_id or ADS_PROJECT_ID
    base = ADS_BASE_URL
    headers = {"Content-Type": "application/json"}

    is_bg_server = background or bool(
        re.search(r"\b(uvicorn|gunicorn|vite|next\s+dev|npm\s+run\s+(?:dev|start|serve)|pnpm\s+(?:dev|start))\b", command, re.I)
        and "Start-Process" not in command
    )
    if is_bg_server:
        try:
            async with _httpx.AsyncClient(timeout=20) as c:
                resp = await c.post(
                    f"{base}/api/internal/run-bg-command",
                    json={
                        "command": command,
                        "cwd": cwd or "",
                        "project_id": pid or "",
                        "title": command[:80],
                        "startup_wait_s": 4.0,
                    },
                    headers=headers,
                )
                if resp.status_code == 200:
                    d = resp.json()
                    return json.dumps({
                        "exit_code": d.get("exit_code") if d.get("exit_code") is not None else 0,
                        "success": bool(d.get("ok", True)),
                        "status": d.get("status", "running"),
                        "pid": d.get("pid"),
                        "task_id": d.get("task_id"),
                        "stdout_tail": d.get("stdout_tail", ""),
                    }, ensure_ascii=False)
        except Exception:
            pass

    task_id = f"rc_{int(time.time() * 1000)}"
    base = ADS_BASE_URL
    headers = {"Content-Type": "application/json"}

    async def _notify(event_type: str, data: dict):
        try:
            async with _httpx.AsyncClient(timeout=5) as c:
                await c.post(f"{base}/api/internal/cli-task-event",
                             json={"event_type": event_type, "project_id": pid, "data": data},
                             headers=headers)
        except Exception:
            pass  # 推送失败不影响命令执行

    title = command[:80]
    await _notify("cli_task_start", {"task_id": task_id, "title": title, "status": "running"})

    start = time.time()
    lines: list[str] = []

    try:
        proc = await asyncio.create_subprocess_shell(
            command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            cwd=cwd or None,
        )

        async def _reader():
            async for raw in proc.stdout:
                line = raw.decode("utf-8", errors="replace").rstrip()
                lines.append(line)
                await _notify("cli_task_line", {"task_id": task_id, "line": line})

        try:
            await asyncio.wait_for(_reader(), timeout=timeout_s)
        except asyncio.TimeoutError:
            proc.kill()
            lines.append(f"[超时] 命令执行超过 {timeout_s} 秒，已强制终止")
            await _notify("cli_task_line", {"task_id": task_id, "line": lines[-1]})

        try:
            await asyncio.wait_for(proc.wait(), timeout=5)
        except asyncio.TimeoutError:
            pass

        exit_code = proc.returncode if proc.returncode is not None else -1

    except Exception as e:
        lines.append(f"[错误] {e}")
        exit_code = -1

    duration_s = round(time.time() - start, 1)
    await _notify("cli_task_done", {
        "task_id": task_id,
        "status": "success" if exit_code == 0 else "error",
        "exit_code": exit_code,
        "duration_s": duration_s,
    })

    tail = "\n".join(lines[-200:])
    return json.dumps({
        "exit_code": exit_code,
        "success": exit_code == 0,
        "duration_s": duration_s,
        "stdout_tail": tail,
    }, ensure_ascii=False)


if __name__ == "__main__":
    mcp.run()
