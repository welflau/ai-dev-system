"""旧版固定轮数与主持人模式的讨论流；由路由提供本次会话的存储和成员调用。"""
import utils
import asyncio
import logging
from contextlib import aclosing
from dataclasses import dataclass
from collections.abc import Callable

from repositories import chat_recording
from services.chat.blackboard import empty_blackboard as _empty_board
from services.chat.blackboard_sections import board_snapshot_text as _board_snapshot_text
from services.chat.blackboard_topics import apply_topic_route
from services.chat.pm_prompts import closing_prompt as _pm_closing_prompt, state_view as _pm_state_view
from services.chat.board_members import _board_agent_prompt, _board_converger_prompt
from services.chat.board_round import Discussion, member_stream
from services.chat.group_roles import _AGENT_CONFIG, _BOARD_DEFAULT_AGENTS, _PM
from services.chat.message_content import _build_user_content, _sse
from utils import now_iso

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BoardHooks:
    store: object
    load_board: Callable
    save_board: Callable
    save_message: Callable
    route_topic: Callable
    decide: Callable
    call_member: Callable


async def fixed_rounds(project_id: str, project: dict, req, hooks):
    from llm_client import llm_client, set_llm_context, clear_llm_context

    _sid = req.chat_session_id or "default"
    _turn_id = utils.generate_id("TURN")

    # 参与 Agent（过滤掉 _AGENT_CONFIG 里不存在的）
    participating = [a for a in (req.agents or _BOARD_DEFAULT_AGENTS) if a in _AGENT_CONFIG]
    if not participating:
        participating = list(_BOARD_DEFAULT_AGENTS)

    # 黑板：优先读既有快照，否则新建（topic = 用户消息）
    board = await hooks.load_board(project_id, _sid) or _empty_board(_sid, project_id, req.message[:80])
    # 主题跟随本轮消息：黑板跨轮累积，但 topic 停留在首条消息会误导（前端显示"主题: 你好"）
    board["topic"] = req.message[:80]

    yield _sse("turn_begin", {"turn_id": _turn_id})
    yield _sse("board_init", {"board": board})

    # 保存用户消息
    try:
        await hooks.save_message(project_id, "user", req.message,
                                 images=req.images, session_id=_sid,
                                 turn_id=_turn_id, speaker="user", kind="message")
    except Exception as _ue:
        logger.warning("board 保存用户消息失败: %s", _ue)

    # 注意：黑板群聊的 prompt 只用 project.name/description/tech_stack，
    # 不依赖 _build_project_context（其 rglob 会遍历整个仓库树，大仓库会卡死事件循环）。
    user_content = _build_user_content(req.message, req.images)

    # 轮内并行、轮间串行
    discussion = Discussion(project_id, _sid, _turn_id, _AGENT_CONFIG, hooks.save_message, hooks.save_board)
    transcript = discussion.transcript
    for round_no in range(1, req.rounds + 1):
        transcript_text = "\n".join(transcript) if transcript else ""
        # 阶段标记：第 1 轮=发散，后续轮=交锋（前端渲染为过程文字，类似思考过程排版）
        _label = "发散" if round_no == 1 else "交锋"
        yield _sse("round_begin", {"round": round_no, "label": _label, "total": req.rounds})

        async def _call_agent(agent_name: str) -> tuple:
            cfg = _AGENT_CONFIG[agent_name]
            sys_prompt = _board_agent_prompt(
                agent_name, cfg, project, board, round_no, transcript_text
            )
            messages = [{"role": "system", "content": sys_prompt},
                        {"role": "user", "content": user_content}]
            set_llm_context(project_id=project_id, agent_type=agent_name,
                            action="group_board", turn_id=_turn_id)
            try:
                data = await llm_client.chat_json(messages, temperature=0.7, max_tokens=1200)
                return agent_name, data
            except Exception as e:
                logger.warning("board %s 第 %d 轮失败: %s", agent_name, round_no, e)
                return agent_name, None
            finally:
                clear_llm_context()

        results = await asyncio.gather(*[_call_agent(a) for a in participating])

        async with aclosing(discussion.receive(board, round_no, results)) as events:
            async for kind, payload in events:
                yield _sse(kind, payload)

    # 收敛器
    converger = "OrchestratorAgent"
    cfg = _AGENT_CONFIG[converger]
    yield _sse("converge_begin", {"agent": converger})
    set_llm_context(project_id=project_id, agent_type=converger,
                    action="group_board_converge", turn_id=_turn_id)
    summary = "（收敛失败，请查看黑板）"
    try:
        messages = [{"role": "system", "content": _board_converger_prompt(converger, cfg, project, board)},
                    {"role": "user", "content": f"用户问题：{req.message}"}]
        summary = (await llm_client.chat(messages, temperature=0.4, max_tokens=1200)).strip()
    except Exception as e:
        logger.warning("board 收敛失败: %s", e)
    finally:
        clear_llm_context()

    yield _sse("converge", {"agent": converger, "content": summary})
    try:
        await hooks.save_message(project_id, "assistant", summary,
                                 action={"type": "group_board_summary",
                                         "agents": participating,
                                         "board": board},
                                 session_id=_sid, turn_id=_turn_id,
                                 speaker=converger, kind="system")
        await chat_recording.finish_turn(hooks.store, project_id, _sid, "completed")
    except Exception as _se:
        logger.warning("board 收敛落库失败: %s", _se)

    yield _sse("message_done", {"turn_id": _turn_id, "full_text": summary})


async def _close_at_limit(discussion, hooks, project, board, user_content, participating):
    from llm_client import llm_client, set_llm_context, clear_llm_context

    # 两种上限共用收尾路径，只总结已有材料。
    yield _sse("converge_begin", {"agent": _PM})
    set_llm_context(project_id=discussion.project_id, agent_type=_PM,
                    action="group_board_converge", turn_id=discussion.turn_id)
    conclusion = ""
    try:
        messages = [{"role": "system", "content": _pm_closing_prompt(_AGENT_CONFIG[_PM], project, board, discussion.transcript)},
                    {"role": "user", "content": user_content}]
        result = await llm_client.chat(messages, temperature=0.4, max_tokens=1200)
        if isinstance(result, str):
            conclusion = result.strip()
    except Exception as e:
        logger.warning("PM 达到上限后生成结论失败: %s", type(e).__name__)
    finally:
        clear_llm_context()

    if conclusion:
        content, status = conclusion, "completed"
        action = {"type": "group_board_summary", "agents": participating, "board": board}
        yield _sse("converge", {"agent": _PM, "content": content})
    else:
        content, status = "本轮讨论已达上限，未生成结论。你可以在本会话中继续讨论。", "incomplete"
        action = {"type": "group_board_incomplete"}
        yield _sse("error", {"message": content})
    try:
        await hooks.save_message(discussion.project_id, "assistant", content, action=action,
                                 session_id=discussion.session_id, turn_id=discussion.turn_id,
                                 speaker=_PM, kind="system")
        await chat_recording.finish_turn(hooks.store, discussion.project_id, discussion.session_id, status)
    except Exception as _se:
        logger.warning("PM 兜底收敛落库失败: %s", _se)
    yield _sse("message_done", {"turn_id": discussion.turn_id, "full_text": conclusion})


async def moderated(project_id: str, project: dict, req, hooks):
    """PM 驱动循环：OrchestratorAgent 主持，动态决定 ask / summarize / conclude，
    直到达成目标或预算耗尽。"""
    from llm_client import llm_client

    _sid = req.chat_session_id or "default"
    _turn_id = utils.generate_id("TURN")

    participating = [a for a in (req.agents or _BOARD_DEFAULT_AGENTS) if a in _AGENT_CONFIG]
    if not participating:
        participating = list(_BOARD_DEFAULT_AGENTS)

    board = await hooks.load_board(project_id, _sid) or _empty_board(_sid, project_id, req.message[:80])

    yield _sse("turn_begin", {"turn_id": _turn_id})
    yield _sse("board_init", {"board": board})
    # 保存用户消息
    try:
        await hooks.save_message(project_id, "user", req.message,
                                 images=req.images, session_id=_sid,
                                 turn_id=_turn_id, speaker="user", kind="message")
    except Exception as _ue:
        logger.warning("board 保存用户消息失败: %s", _ue)

    user_content = _build_user_content(req.message, req.images)

    # 话题路由 + 目标提炼（一次 LLM 调用）：PM 判断 continue / resume 旧分支 / new 新话题
    yield _sse("pm_thinking", {"stage": "goal"})
    earlier_titles = [n.get("title") for n in (board.get("topic_nodes") or []) if n.get("title")]
    route = await hooks.route_topic(llm_client, project, req.message, user_content, _turn_id,
                                  current_topic=board.get("topic") or "", earlier_titles=earlier_titles)
    relation = apply_topic_route(board, route, req.message, participating, force_new=req.force_new_topic)
    if relation in ("new", "resume"):
        await hooks.save_board(board)
    if relation == "new":
        yield _sse("pm_goal", {"goal": board["goal"]})

    # 路由结果透明化：让用户看到这条消息被判成了延续/恢复/新话题；
    # board 全量随事件下发——换话题/恢复分支后侧栏黑板立即同步（不等第一轮 board_update）
    yield _sse("topic_route", {"relation": relation, "title": board.get("topic") or "", "board": board})

    # 小结和空发言都不能算作成员回应；用户原题在整次讨论中保留。
    discussion = Discussion(project_id, _sid, _turn_id, _AGENT_CONFIG, hooks.save_message, hooks.save_board)
    transcript = discussion.transcript
    agent_round_no = 0

    # 用户 @ 点名（需求：@ 的 Agent 要能读到会议上下文）——首个动作强制为对该 Agent 的 ask
    forced_ask = None
    if req.force_ask_agent and req.force_ask_agent in _AGENT_CONFIG:
        if req.force_ask_agent not in participating:
            participating.append(req.force_ask_agent)
        forced_ask = {"action": "ask", "targets": [req.force_ask_agent],
                      "question": req.message, "reason": "用户直接点名"}

    # PM 决策循环
    for step in range(1, req.max_pm_decisions + 1):
        if forced_ask:
            decision = forced_ask
            forced_ask = None  # 只在首轮生效
        else:
            yield _sse("pm_thinking", {"stage": "decide"})
            state_view = _pm_state_view(board, transcript, req.message, has_public_reply=discussion.has_public_reply)
            decision = await hooks.decide(llm_client, project, state_view, _turn_id)
            if not isinstance(decision, dict):
                decision = {"action": "ask", "targets": [], "question": req.message,
                            "reason": "决策解析失败，降级为全体发问"}

        action = decision.get("action") or "ask"
        reason = decision.get("reason") or ""
        yield _sse("pm_action", {
            "action": action,
            "targets": decision.get("targets") or [],
            "question": decision.get("question") or "",
            "reason": reason,
            "step": step,
        })

        if action == "conclude":
            conclusion = (decision.get("conclusion") or "").strip() or "（未给出结论）"
            # 终结论写入 summary 分区（跨消息记忆用），但不发 pm_summary 事件——
            # 避免与下方 converge 渲染出两张内容重复的卡片
            board.setdefault("summary", []).append(
                {"author": _PM, "content": conclusion, "ts": now_iso()})
            # 终结论摘要写入 decisions（黑板「共识」分区，侧栏可见）
            first_line = next((ln.strip() for ln in conclusion.splitlines() if ln.strip()), conclusion)
            board.setdefault("decisions", []).append(
                {"agent": _PM, "content": first_line[:150], "ts": now_iso()})
            await hooks.save_board(board)
            yield _sse("converge", {"agent": _PM, "content": conclusion})
            try:
                await hooks.save_message(project_id, "assistant", conclusion,
                                         action={"type": "group_board_summary",
                                                 "agents": participating, "board": board},
                                         session_id=_sid, turn_id=_turn_id,
                                         speaker=_PM, kind="system")
                await chat_recording.finish_turn(hooks.store, project_id, _sid, "completed")
            except Exception as _se:
                logger.warning("PM 收敛落库失败: %s", _se)
            yield _sse("message_done", {"turn_id": _turn_id, "full_text": conclusion})
            return

        if action == "summarize":
            summary_text = (decision.get("summary") or "").strip()
            if not summary_text:
                summary_text = "阶段小结：\n" + _board_snapshot_text(board)
            board.setdefault("summary", []).append(
                {"author": _PM, "content": summary_text, "ts": now_iso()})
            await hooks.save_board(board)
            yield _sse("pm_summary", {"summary": summary_text, "ts": now_iso()})
            yield _sse("board_update", {"board": board, "round": agent_round_no,
                                        "changed_sections": ["summary"]})
            continue

        # action == ask（默认）
        targets = [t for t in (decision.get("targets") or []) if t in participating]
        if not targets:
            targets = participating
        question = (decision.get("question") or "").strip() or req.message
        agent_round_no += 1
        yield _sse("round_begin", {"round": agent_round_no, "label": "发散", "total": req.max_agent_rounds})

        # 流式回复：与会者的思考/正文增量经 queue 直播到 SSE
        previous = "\n".join(transcript)
        def ask(name, queue):
            return hooks.call_member(llm_client, project_id, name, project, board, question, previous, queue, _turn_id)
        async with aclosing(member_stream(targets, ask)) as stream:
            async for kind, payload in stream:
                if kind == "delta":
                    yield _sse("agent_stream", payload)
                else:
                    results = payload
        async with aclosing(discussion.receive(board, agent_round_no, results)) as events:
            async for kind, payload in events:
                yield _sse(kind, payload)

        if agent_round_no >= req.max_agent_rounds:
            # ask 发散轮数耗尽：跳出循环，落到下方兜底强制收敛
            break

    async with aclosing(_close_at_limit(discussion, hooks, project, board, user_content, participating)) as closing:
        async for event in closing:
            yield event
