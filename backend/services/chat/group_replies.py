"""项目 / 全局的群聊回复。只请求一次项目上下文；多角色故障互不影响。"""
import asyncio
import logging
from services.chat.group_roles import _AGENT_CONFIG, _DEFAULT_AGENT, _KEYWORD_ROUTES, _BOARD_DEFAULT_AGENTS
from services.chat.message_content import _build_user_content

logger = logging.getLogger(__name__)


def member_for(message, agent):
    if agent in _AGENT_CONFIG:
        return agent
    lowered = message.lower()
    return next((target for word,target in _KEYWORD_ROUTES.items() if word.lower() in lowered), _DEFAULT_AGENT)


def prompt(agent_name, project, context, collective):
    if project is None:
        return f"""{_AGENT_CONFIG[agent_name]['persona']}

## 全局模式（无当前项目）
用户尚未打开具体项目，处于项目列表页。回复应通用、专业，不依赖具体项目上下文。
回复不超过 300 字。"""
    req_summary = "\n".join(f"  - [{r['status']}] {r['title']} (ID: {r['id']})"
                            for r in context.get("recent_requirements", [])[:5]) or "  暂无需求"
    ticket_summary = context.get("ticket_summary","暂无工单")
    header = f"""{_AGENT_CONFIG[agent_name]['persona']}

## 当前项目：{project['name']}
- 描述：{project.get('description') or '无'}
- 技术栈：{project.get('tech_stack') or '未指定'}

## 需求概况
{req_summary}

## 工单概况
{ticket_summary}

"""
    if collective:
        return header + """## 群聊规则
- 你正在参加一个多 Agent 群聊，其他 Agent（DevAgent、TestAgent、OrchestratorAgent）也会同时发言
- 请只从 **你自己的专业视角** 简短地回应用户，不要重复其他 Agent 会说的内容
- 回复控制在 150 字以内，简洁有力
- 不要说"我来补充一下"或"如 DevAgent 所说"之类的话，直接说你的观点"""
    return header + f"""请以 {agent_name} 的身份简洁地回复用户，不超过 300 字。"""


def display(agent, reply):
    cfg = _AGENT_CONFIG[agent]
    return {"agent":agent, "reply":reply, "emoji":cfg["emoji"], "color":cfg["color"]}


async def replies(req, project, context, *, collective=False, save_message=None):
    from llm_client import llm_client, set_llm_context, clear_llm_context
    history = [{"role":m.role,"content":m.content} for m in (req.history or [])[-(8 if collective else 10):]]
    user = {"role":"user","content":_build_user_content(req.message, req.images)}
    pid = project["id"] if project else None
    action = "group_chat_all" if collective else ("group_chat" if project else "global_group_chat")

    async def reply(agent):
        messages = [{"role":"system","content":prompt(agent, project, context, collective)}, *history, user]
        set_llm_context(project_id=pid, agent_type=agent, action=action)
        try:
            text = await llm_client.chat(messages, temperature=0.8 if collective else 0.75, max_tokens=600 if collective else 1000)
            return display(agent, text.strip())
        finally:
            clear_llm_context()

    if collective:
        results = await asyncio.gather(*(reply(a) for a in _BOARD_DEFAULT_AGENTS), return_exceptions=True)
        for i, result in enumerate(results):
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, Exception):
                results[i] = display(_BOARD_DEFAULT_AGENTS[i], "（暂时无法回复）")
        return results
    agent = member_for(req.message, req.agent)
    item = await reply(agent)
    if req.chat_session_id and save_message:
        owner = pid or "__global__"
        try:
            await save_message(owner,"user",req.message,images=req.images,session_id=req.chat_session_id)
            await save_message(owner,"assistant",item["reply"],session_id=req.chat_session_id,action={
                "type":"group_agent_reply","agent":agent,"emoji":item["emoji"],"color":item["color"],
            })
        except Exception:
            logger.warning("群聊回复未保存: %s", req.chat_session_id, exc_info=True)
    return item
