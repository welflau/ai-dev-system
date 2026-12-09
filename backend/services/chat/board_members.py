"""群聊成员提示词、主持人决策与单个成员的流式回复。"""
import asyncio
import json
import logging
from contextlib import aclosing

from llm.public_config import model_config
from services.chat.agent_reply import AgentReplyStream
from services.chat.legacy_protocol import try_fix_json as _try_fix_json
from services.chat.blackboard_sections import board_snapshot_text as _board_snapshot_text
from services.chat.pm_prompts import goal_prompt as _pm_goal_prompt, decision_prompt as _pm_decision_prompt
from services.chat.group_roles import _AGENT_CONFIG, _PM

logger = logging.getLogger(__name__)


def _board_agent_prompt(
    agent_name: str, cfg: dict, project: dict, board: dict, round_no: int, transcript: str
) -> str:
    """某 Agent 某轮的 system prompt（要求三态输出）。"""
    return f"""{cfg['persona']}

## 当前项目：{project.get('name', '')}
- 描述：{project.get('description') or '无'}
- 技术栈：{project.get('tech_stack') or '未指定'}

## 黑板当前状态（第 {round_no} 轮开始前）
{_board_snapshot_text(board)}

## 上一轮其他 Agent 的发言
{transcript or '（第一轮，暂无）'}

## 你的任务（第 {round_no} 轮）
1. 从**你自己的专业视角**发表一段公开观点 public_message（200 字以内，直接说观点，不要说"我来补充"）。
2. 写一句内部思考 thought（说明你如何判断、支持/反对哪条提案，简短，不对外）。{'（这是交锋轮，请针对上一轮其他 Agent 的观点批判、补充或修正）' if round_no > 1 else ''}
3. 若要更新黑板，给出 blackboard_writes（可选，可为空数组）。每个元素 {{"section","op","content"}}，section ∈ {{facts, proposals, open_questions, decisions, artifacts}}，op ∈ {{add, remove}}。

只输出一个 JSON 对象，不要 markdown 代码块：
{{"public_message":"...", "thought":"...", "blackboard_writes":[{{"section":"proposals","op":"add","content":"..."}}]}}"""


def _board_converger_prompt(converger: str, cfg: dict, project: dict, board: dict) -> str:
    return f"""{cfg['persona']}

## 当前项目：{project.get('name', '')}

## 黑板最终状态（辩论已结束）
{_board_snapshot_text(board)}

## 你的任务：作为收敛器给出最终结论
- 提炼已达成共识（写入 decisions），明确保留分歧（open_questions 原样保留，不要抹掉）。
- 输出 300 字以内的结构化结论，用要点列出「共识 / 分歧 / 下一步」。

直接输出结论文本，不要 JSON。"""


# ==================== PM 驱动循环（Phase 1）====================



def _pm_agent_prompt(agent_name: str, cfg: dict, project: dict, board: dict, question: str, transcript_text: str) -> str:
    goal = board.get("goal") or {}
    return f"""{cfg['persona']}

## 当前项目：{project.get('name', '')}
- 技术栈：{project.get('tech_stack') or '未指定'}

## 讨论目标
{goal.get('goal', '（未定）')}

## 黑板当前状态
{_board_snapshot_text(board)}

## 最近发言
{transcript_text or '（暂无）'}

## PM 正在问你（请聚焦回答，不跑题、不重复他人已说内容）
{question}

## 你的任务
1. 公开观点 public_message：用 **Markdown 排版**——代码/命令用 ```语言 代码块（标注语言），
   文件路径、函数名、标识符用反引号 `code`，要点用列表；长度按内容需要，代码证据该贴就贴。
2. 内部思考 thought（简短，说明你如何判断）。
3. **必须**写黑板 blackboard_writes：把你这轮观点的核心一句话写入（通常 section=proposals；
   发现事实类信息写 facts；提出待解问题写 open_questions）。content 用一句话摘要，不要整段粘贴。
   section ∈ {{facts, proposals, open_questions, decisions, artifacts}}，op ∈ {{add, remove}}。

注意：public_message 里的 JSON 字符串值需转义换行（\\n）和引号，代码块内容原样保留。

只输出 JSON，不要 markdown 包裹：
{{"public_message":"...", "thought":"...", "blackboard_writes":[{{"section":"proposals","op":"add","content":"..."}}]}}"""


async def _pm_route_topic(llm_client, project: dict, message: str, user_content, _turn_id: str,
                          current_topic: str = "", earlier_titles: list = None):
    """话题路由 + 目标提炼（一次 LLM 调用同时完成）。
    返回 {topic_relation: continue|resume|new, topic_title, goal, acceptance_criteria, participants}；
    失败返回 None（调用方降级为 continue）。"""
    from llm_client import set_llm_context, clear_llm_context
    pm_cfg = _AGENT_CONFIG[_PM]
    sys_prompt = _pm_goal_prompt(pm_cfg, project, message, current_topic, earlier_titles)
    messages = [{"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_content}]
    set_llm_context(project_id=None, agent_type=_PM, action="group_board_pm_goal", turn_id=_turn_id)
    try:
        data = await llm_client.chat_json(messages, temperature=0.3, max_tokens=1500)
        if isinstance(data, dict) and data.get("topic_relation"):
            return data
        return None
    except Exception as e:
        logger.warning("PM 话题路由失败: %s", e)
        return None
    finally:
        clear_llm_context()


async def _pm_decide(llm_client, project: dict, state_view: str, _turn_id: str):
    """PM 决策：返回动作 JSON dict；失败返回 None。"""
    from llm_client import set_llm_context, clear_llm_context
    pm_cfg = _AGENT_CONFIG[_PM]
    sys_prompt = _pm_decision_prompt(pm_cfg, project, state_view)
    messages = [{"role": "system", "content": sys_prompt},
                {"role": "user", "content": "请决定下一步动作。"}]
    set_llm_context(project_id=None, agent_type=_PM, action="group_board_pm_decide", turn_id=_turn_id)
    try:
        return await llm_client.chat_json(messages, temperature=0.4, max_tokens=1200)
    except Exception as e:
        logger.warning("PM 决策失败: %s", e)
        return None
    finally:
        clear_llm_context()


async def _pm_call_agent_stream(llm_client, project_id: str, agent_name: str, project: dict, board: dict,
                                question: str, transcript_text: str, queue: asyncio.Queue,
                                _turn_id: str) -> tuple:
    """流式版与会者回复：thinking_delta / public_message 增量推入 queue（供 SSE 直播），
    返回 (agent_name, data)。仅 CLI 格式支持流式，其余降级 chat_json。"""
    from llm_client import get_effective_llm_client, set_llm_context, clear_llm_context
    cfg = _AGENT_CONFIG[agent_name]
    sys_prompt = _pm_agent_prompt(agent_name, cfg, project, board, question, transcript_text)
    messages = [{"role": "system", "content": sys_prompt},
                {"role": "user", "content": question}]
    set_llm_context(project_id=project_id, agent_type=agent_name,
                    action="group_board_pm", turn_id=_turn_id)
    try:
        client = await get_effective_llm_client()
        if model_config(client).api_format != "cli":
            data = await llm_client.chat_json(messages, temperature=0.7, max_tokens=1200)
            return agent_name, data
        stream = AgentReplyStream()
        try:
            async with aclosing(client._call_cli_stream(messages, 0.7, 1200)) as events:
                async for ev in events:
                    et = ev.get("type", "")
                    if et == "thinking_delta":
                        d = ev.get("delta") or ""
                        if d:
                            await queue.put({"agent": agent_name, "kind": "thinking", "delta": d})
                    elif et == "text_delta":
                        d = ev.get("delta") or ""
                        if d:
                            pd = stream.feed(d)
                            if pd:
                                await queue.put({"agent": agent_name, "kind": "content", "delta": pd})
                    elif et == "error":
                        break
        except Exception as e:
            logger.warning("PM %s 流式回复异常: %s", agent_name, e)
        text = stream.text.strip()
        if not text:
            return agent_name, None
        cleaned = text
        if cleaned.startswith("```"):
            cleaned = "\n".join(l for l in cleaned.split("\n") if not l.strip().startswith("```"))
        try:
            return agent_name, json.loads(cleaned)
        except json.JSONDecodeError:
            fixed = _try_fix_json(cleaned)
            if fixed is not None:
                return agent_name, fixed
            return agent_name, cleaned
    finally:
        clear_llm_context()
