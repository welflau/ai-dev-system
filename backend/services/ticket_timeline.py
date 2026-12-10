"""合并工单日志和评论；再按时序补上阶段、运行状态、产物和可用的跳转。"""
from ticket_stages import stage_is_ready
import json
import logging

from repositories import ticket_timeline as rows
from services import timeline_links
from services.media_previews import annotate_media_previews
from services.ticket_gate import _parse_ticket_result, collect_ticket_output_files, load_ticket_pending_gate

logger = logging.getLogger(__name__)


# 次级日志的 action 前缀（默认折叠）
# command_run 进这里：单条命令是执行细节，不是叙事节点；失败的会因 level='error'
# 被 _classify_tier 自动提到 primary，正合需要。
# llm_call 不在这里：它是「Agent 正在跟模型说话」的叙事节点，主时间轴要能看见。
# react_tool / ToolSearch / Read 才是刷屏的工具流水，默认进「工具流水」。
_SECONDARY_ACTIONS = {"chat:", "tool_call", "shell_exec",
                      "react_tool", "skill_step_start", "command_run"}

# OpenSpec / 建单等生命周期事件必须进主时间轴（否则 started=info 会被扔进「详细日志」
# 而 partial=warning 留在主轴，出现「部分完成在前、启动在后」的假乱序）
_PRIMARY_ACTIONS = {
    "create", "assign", "accept", "complete", "blocked", "cancelled",
    "openspec_propose_started", "openspec_propose", "openspec_propose_partial",
    "openspec_propose_failed", "openspec_artifact",
    "openspec_apply_started", "openspec_apply", "openspec_apply_partial",
    "openspec_apply_failed", "openspec_verify", "openspec_verify_failed",
    "openspec_archive",
    "skill_workflow_start", "thought_start", "llm_call",
    "phase_complete", "manual_action", "verification_approved",
    "verification_rejected", "artifact_added", "milestone_architecture",
    # checkpoint / before_write 单独分流；仅 ticket_start、phase_boundary、restore 上主轴
    "checkpoint_restore", "revert",
}


def _classify_tier(item: dict) -> str:
    """判断时间轴条目的展示级别：primary / secondary"""
    if item.get("_type") == "comment":
        return "primary"
    action = item.get("action", "") or ""
    level  = item.get("level", "info") or "info"

    # 错误/警告级别 → primary
    if level in ("error", "warn", "warning"):
        return "primary"
    # 状态变更 → primary
    if item.get("from_status") or item.get("to_status"):
        return "primary"
    # Checkpoint：写前增量进详细日志；起点/阶段边界留主轴（可还原）
    if action == "checkpoint":
        trigger = (item.get("_detail") or {}).get("trigger") or ""
        if trigger == "before_write":
            return "secondary"
        return "primary"
    # 明确的主轴生命周期事件（含 OpenSpec started，避免与 partial 分层导致假乱序）
    if action in _PRIMARY_ACTIONS:
        return "primary"
    # 步骤完成 → primary
    if action == "skill_step_done":
        return "primary"
    # thought_done 标记 Agent 阶段完成 → 一律 primary
    if action == "thought_done":
        return "primary"
    # 工具流水 / 步骤开始 → secondary（llm_call 已在 _PRIMARY_ACTIONS）
    for prefix in _SECONDARY_ACTIONS:
        if action.startswith(prefix) or action == prefix:
            return "secondary"
    return "secondary"


def stages(row, ticket_id, items, *, sop=None) -> tuple:
    """给时间轴条目标注所属 SOP 阶段 / UI 大组（前端按此做树形分组）。

    返回 (items, groups)：groups 是 UI 大组的声明序，前端拿它定树干顺序。
    为什么放后端：阶段归属是 SOP 知识（trigger_on、pipeline_view 的分组），
    前端再抄一份必然和 yaml 漂移 —— 装了 ue_test_gen fragment 就多一个阶段，
    前端硬编码的表不会自己长出来。

    三段式判定，顺序有讲究：
      ① action 命中 SOP stage —— 最准（complete/code_review/accept 都带）；
      ② from_status 命中 trigger_on —— 「在 X 状态上干活」= 干活的是 trigger_on==X 那个 stage；
      ③ 都不命中 → **继承前一条**。这条最关键：实测 6584 条 thought_start、
         4093 条 llm_call、197 条 checkpoint 完全没有 action 映射也没有 status，
         只按 ①② 标的话 90% 的日志会挂在「未归类」下，树就白建了。
         时间轴是时序的，一条没有身份的日志属于当时正在跑的那个阶段。

    拿不到 traits / compose 失败 → 原样返回不标注，前端退回平铺（现状），不报错。
    """
    try:
        from sop.loader import build_stage_index, compose_sop
        if sop is None:
            traits = json.loads((row or {}).get("traits") or "[]")
            if not isinstance(traits, list) or not traits:
                return items, []
            sop = compose_sop(traits=traits, ticket_type=(row or {}).get("type"))
        idx = build_stage_index(sop)
    except Exception as e:
        logger.warning("时间轴阶段标注失败（%s），退回平铺: %s", ticket_id, e)
        return items, []

    by_action = idx["by_action"]
    by_status = idx["by_from_status"]
    last = None

    for item in items:
        hit = None
        if item.get("_type") == "comment":
            # 评论的 phase 存的就是状态名（development_done / architecture_done…），
            # 'milestone' 之类的非状态值查不到 → 落到继承。
            hit = by_status.get(item.get("phase") or "")
        else:
            hit = by_action.get(item.get("action") or "") \
                or by_status.get(item.get("from_status") or "")

        if hit:
            last = hit
            item["_stage"] = hit["stage"]
            item["_stage_name"] = hit["stage_name"]
            item["_stage_group"] = hit["group"]
            item["_stage_exact"] = True
        elif last:
            item["_stage"] = last["stage"]
            item["_stage_name"] = last["stage_name"]
            item["_stage_group"] = last["group"]
            item["_stage_exact"] = False   # 继承来的，前端不该拿它当权威

    return items, idx["groups"]


_TERMINAL_TICKET_STATUSES = {
    "completed", "accepted", "done", "blocked", "cancelled",
}


def _step_pair_key(item: dict) -> tuple:
    detail = item.get("_detail") or {}
    return (
        item.get("agent_type") or "",
        detail.get("step_index") or 0,
        detail.get("step_name") or "",
    )


def _promote_in_flight_steps(items: list, ticket_status: str = "") -> list:
    """把当前轮次里尚未收到 done/error 的 skill_step_start 提上主时间轴。

    为什么不在 _classify_tier 里一刀切把所有 skill_step_start 设为 primary：
    已完成步骤的 start 留在主轴只会让每个步骤出现两行（开始 + 完成）。
    但正在跑的那一步还没有 done，沉在「详细日志」里会让主时间轴停在上一条
    已完成步骤，看不出当前卡在哪。

    只看最后一条 thought_start / tool_start / assign 之后的尾段；若那条
    skill_step_start 后面还没有同步骤的 done/error，且后面也没有 thought_done /
    complete / reject / blocked 收尾，就标 `_tier='primary'` + `_running=True`。
    """
    if (ticket_status or "") in _TERMINAL_TICKET_STATUSES:
        return items

    log_indices = [idx for idx, it in enumerate(items) if it.get("_type") == "log"]
    if not log_indices:
        return items

    # 找最近一次 Agent 动作起点
    boundary = 0
    for idx in reversed(log_indices):
        act = items[idx].get("action") or ""
        if act in ("thought_start", "tool_start", "assign"):
            boundary = idx
            break

    tail = [idx for idx in log_indices if idx >= boundary]
    # 若尾段已经收尾（thought_done / tool_done / complete / reject / blocked），说明不在跑
    for idx in tail:
        if (items[idx].get("action") or "") in (
            "thought_done", "tool_done", "complete", "reject", "blocked", "cancelled",
        ):
            return items

    finished_keys = set()
    for idx in tail:
        act = items[idx].get("action") or ""
        if act in ("skill_step_done", "skill_step_error"):
            finished_keys.add(_step_pair_key(items[idx]))

    # 尾段里同 key 只取最后一条未完结的 start
    in_flight_idx = None
    for idx in tail:
        it = items[idx]
        if (it.get("action") or "") == "skill_step_start":
            if _step_pair_key(it) not in finished_keys:
                in_flight_idx = idx

    from llm_client import get_ticket_live_stream
    live_text = get_ticket_live_stream(items[tail[0]].get("ticket_id") or "")

    if in_flight_idx is not None:
        items[in_flight_idx]["_tier"] = "primary"
        items[in_flight_idx]["_running"] = True
        if live_text:
            items[in_flight_idx]["_live_stream"] = live_text

    # 尾段里把「正在跑」标到人能看懂的节点上：当前步骤 / 当前 LLM / 当前思考。
    # 不要标 react_tool —— 那会把主时间轴变成工具流水。
    marked_llm = False
    marked_thought = False
    for idx in reversed(tail):
        act = items[idx].get("action") or ""
        if not marked_llm and act == "llm_call":
            items[idx]["_tier"] = "primary"
            items[idx]["_running"] = True
            if live_text:
                items[idx]["_live_stream"] = live_text
            marked_llm = True
        if not marked_thought and act in ("thought_start", "tool_start"):
            items[idx]["_running"] = True
            if live_text and in_flight_idx is None and not marked_llm:
                items[idx]["_live_stream"] = live_text
            if act == "tool_start":
                items[idx]["_tier"] = "primary"
            marked_thought = True
        if marked_llm and marked_thought:
            break

    return items


async def gate_files(store, ticket, ticket_id, items) -> list:
    """人审 *_ready 的日志/评论补上产物 chip 和确认卡锚点。"""
    if not ticket or not any((i.get("_detail") or {}).get("skill_status") == "waiting_human" or
                             stage_is_ready(str(i.get("to_status") or "")) or
                             stage_is_ready(str(i.get("phase") or "")) for i in items):
        return items
    pending = await load_ticket_pending_gate(store, ticket.get("project_id") or "", ticket_id, ticket=ticket)
    result = _parse_ticket_result(ticket)
    files = collect_ticket_output_files(
        result=result,
        pending_gate=pending,
        ticket_id=ticket_id,
    )
    # 旧评论没写路径时才回退到产物表；有确认卡就只挂卡上的文件，避免把角色图贴到试片确认上。
    if not files:
        try:
            arts = await rows.artifact_paths(store, ticket_id)
        except Exception:
            logger.debug("工单 %s 无法读取产物路径", ticket_id, exc_info=True)
            arts = []
        files = collect_ticket_output_files(
            artifacts=arts,
            result=result,
            pending_gate=pending,
            ticket_id=ticket_id,
        )
    if not files and not pending:
        return items
    for item in items:
        to_st = str(item.get("to_status") or "")
        phase = str(item.get("phase") or "")
        det = item.get("_detail") or {}
        waiting = (
            det.get("skill_status") == "waiting_human"
            or stage_is_ready(to_st)
            or stage_is_ready(phase)
        )
        if not waiting:
            continue
        if files:
            existing = list(item.get("_report_files") or [])
            for f in files:
                if f not in existing:
                    existing.append(f)
            item["_report_files"] = existing
        if pending:
            item["_gate"] = {
                "message_id": pending.get("_message_id") or "",
                "session_id": pending.get("session_id") or "",
            }
    return items


def merge(logs, comments):
    items = []
    # 建 log_id → item 索引快查表，用于把 reply 评论注入到对应 log 下方
    log_id_to_idx: dict = {}

    # 处理日志条目
    for log in logs:
        item = dict(log)
        item["_type"] = "log"
        item["_inline_comments"] = []   # 该 log 下挂的评论
        try:
            detail_obj = json.loads(item.get("detail") or "{}")
            item["_message"] = detail_obj.get("message", "")
            item["_detail"] = detail_obj
        except (ValueError, TypeError, AttributeError):
            item["_message"] = item.get("detail", "")
            item["_detail"] = {}
        item["_tier"] = _classify_tier(item)
        log_id_to_idx[item["id"]] = len(items)
        items.append(item)

    # 处理评论条目：先建索引，再做两次遍历
    # 第一遍：收集所有 human 评论和未绑定的 loose 评论
    comment_id_to_item: dict = {}
    log_bound: list = []      # 绑定到 log 的评论
    loose_comments: list = [] # 独立评论（含 human 评论和无父的 agent 评论）

    for comment in comments:
        item = dict(comment)
        item["_type"] = "comment"
        item["_tier"] = "primary"
        item["_replies"] = []   # agent 回复将注入到这里
        comment_id_to_item[item["id"]] = item

        reply_log_id = item.get("reply_to_log_id")
        if reply_log_id and reply_log_id in log_id_to_idx:
            log_bound.append(item)
        else:
            loose_comments.append(item)

    # 第二遍：把有 reply_to_comment_id 的 agent 评论嵌入到父评论的 _replies
    standalone_loose: list = []
    for item in loose_comments:
        parent_id = item.get("reply_to_comment_id")
        if parent_id and parent_id in comment_id_to_item:
            comment_id_to_item[parent_id]["_replies"].append(item)
            # agent 回复不再独立出现，不加入主列表
        else:
            standalone_loose.append(item)

    # 把绑定到 log 的评论注入
    for item in log_bound:
        items[log_id_to_idx[item["reply_to_log_id"]]]["_inline_comments"].append(item)

    # 把无绑定评论加入主列表
    items.extend(standalone_loose)

    # 按时间升序合并
    items.sort(key=timeline_links.sort_time)
    return items



async def view(store, ticket_id, *, include_sop=False):
    logs, comments = await rows.logs_and_comments(store, ticket_id)
    items = merge(logs, comments)
    ticket = await rows.context(store, ticket_id)
    sop = None
    if include_sop:
        from services.canvas_sop import effective_sop, project_sop
        sop = effective_sop(ticket)
    items, groups = stages(ticket, ticket_id, items, sop=sop)
    result = {"timeline": items, "total": len(items), "stage_groups": groups}
    if include_sop:
        result["sop"] = project_sop(sop, ticket, items)
    _promote_in_flight_steps(items, ticket_status=(ticket or {}).get("status") or "")
    await timeline_links.chat_anchors(store, ticket_id, items)
    await timeline_links.command_refs(store, ticket_id, items)
    await annotate_media_previews(store, ticket_id, items)
    await gate_files(store, ticket, ticket_id, items)
    result["total"] = len(items)
    return result
