"""
AI 自动开发系统 - 聊天 API
支持三种模式：
1. 全局聊天（项目内）：用户与 AI 自由对话，支持通过对话发起需求等操作
2. 全局聊天（无项目）：项目列表页的 AI 对话，支持创建项目
3. Job 聊天历史：加载某个工单的 AI 对话记录
"""
import config
import git_manager
import utils
from services.chat import confirmed_writes
from services.chat.project_shortcuts import _detect_and_handle_path, _detect_open_project, _detect_new_h5_project, _expand_file_refs
from services.chat import board_discussion, group_replies, chat_media, attachments
from services.chat.chat_media import _save_images, _history_images_to_blocks
from services.chat.attachments import _extract_pdf, _extract_docx
from services.chat.board_members import (
    _board_agent_prompt, _board_converger_prompt, _pm_agent_prompt, _pm_route_topic, _pm_decide, _pm_call_agent_stream,
)
from services.chat.group_roles import _AGENT_CONFIG, _BOARD_DEFAULT_AGENTS, _DEFAULT_AGENT, _KEYWORD_ROUTES, _PM
from services.chat.message_content import _build_user_content, _sse
from chat_tool_labels import TOOL_LABELS as _TOOL_LABELS_PY
from actions.host_operations import server_action
from runtime_facade import registered_agents
import asyncio
import json
import logging
from services.chat.board_round import Discussion, member_stream, NO_PUBLIC_REPLY as _NO_PUBLIC_REPLY
from fastapi import APIRouter, HTTPException
from typing import Optional, List, Dict, Any, Union
from services.chat import project_context
from services.chat.project_context import load_knowledge as _load_knowledge_content
from services.chat.project_prompt import render as _build_system_prompt
from services.chat import mcp_cards
from repositories import bugs as bug_repo, chat_recording, requirement_lifecycle
from repositories import tickets as ticket_repo
from repositories import projects as project_repo
from database import db
from utils import generate_id, now_iso
from events import event_manager
from services.chat.legacy_protocol import (
    clean_action_tags as _clean_action_tags, execute as execute_legacy_action, try_fix_json as _try_fix_json,
)
from services.chat.agent_reply import AgentReplyStream, split_reply as _parse_agent_three_state
from services.chat.feed_messages import display_text as _content_to_display_text
from services.chat.ticket_feed import FEED_LOG_ACTIONS, project_feed, ticket_feed
from services.chat.blackboard import (
    empty_blackboard as _empty_board, load_blackboard as _load_blackboard, save_blackboard as _save_blackboard,
)
from services.chat.blackboard_sections import (
    apply_board_writes as _apply_board_writes, board_snapshot_text as _board_snapshot_text,
)
from services.chat.blackboard_topics import apply_topic_route
from services.chat.pm_prompts import (
    closing_prompt as _pm_closing_prompt, decision_prompt as _pm_decision_prompt,
    goal_prompt as _pm_goal_prompt, state_view as _pm_state_view,
)
from services.chat.cli_state import state as _cli_state
from services.chat.cli_tasks import _cli_task_add, _cli_task_finish, _cli_task_db_upsert, _cancel_cli_task_impl
from services.chat.environment_services import _probe_local_port, _kill_process_on_port, _find_bg_task_for_port
from .environment import (
    router as environment_router, internal_router, cli_task_event, run_bg_command,
    start_project_env_service, stop_project_env_service, get_project_env_services_status,
    _CliTaskEventRequest, _RunBgCommandRequest, _EnvServiceStartRequest, _EnvServiceStopRequest,
)
_CLI_TASKS = _cli_state.tasks
_BG_COMMAND_PROCS = _cli_state.processes
from .blackboard import get_group_board as get_group_board, router as blackboard_router
from .cli_task_reads import (
    global_router as global_cli_task_reads, project_router as project_cli_task_reads,
    list_cli_tasks as list_cli_tasks, get_cli_task as get_cli_task,
    global_list_cli_tasks as global_list_cli_tasks, global_get_cli_task as global_get_cli_task,
)
from .project_history import get_chat_history as get_chat_history, router as project_history_router
from .session_creation import (
    global_router as global_session_creation, project_router as project_session_creation,
    SessionCreateRequest as SessionCreateRequest,
    create_global_session as create_global_session, create_session as create_session,
)
from .session_deletion import (
    global_router as global_session_deletion, project_router as project_session_deletion,
    delete_all_global_sessions as delete_all_global_sessions, delete_all_sessions as delete_all_sessions,
    delete_global_session as delete_global_session, delete_session as delete_session,
)
from .session_lists import (
    global_router as global_session_lists, project_router as project_session_lists,
    list_global_sessions as list_global_sessions, list_sessions as list_sessions,
)
from .session_messages import (
    global_router as global_session_messages, project_router as project_session_messages,
    get_global_session_messages as get_global_session_messages, get_session_messages as get_session_messages,
)
from .session_trace import (
    global_router as global_trace_router, project_router as project_trace_router,
    get_global_session_trace as get_global_session_trace, get_session_trace as get_session_trace,
)
from services.chat import message_recording, message_replies, streaming
from services.chat.message_recording import snapshot_model as _snapshot_llm_meta
from services.chat.streaming import mcp_status_events as _stream_mcp_status_events
from services.chat.tool_callbacks import project_card as _mcp_project_card, requirement_control as _mcp_requirement_control
from services.chat.notifications import state as _notifications
from . import (
    cli_cancellation, confirmations, conversation_files, global_messages, group_messages,
    local_preview, mcp_callbacks, project_messages,
)
from .payloads import (
    ChatMessage,
    ChatRequest,
    ChatResponse,
    GroupChatRequest,
    GroupChatResponse,
    GroupChatAllResponse,
    GroupBoardRequest,
    SaveToRepoRequest,
    ConfirmRequirementRequest,
    ConfirmBugRequest,
    ConfirmGenerateImageRequest,
    ConfirmGenerateVideoRequest,
    ConfirmCloseRequirementRequest,
    ActionStatePatchRequest,
    GlobalChatRequest,
    GlobalChatResponse,
    LocalPreviewRequest,
    ConfirmCreateProjectRequest,
    _GlobalMcpActionRequest,
    _McpActionRequest,
)

# 兼容 Agent 生产者及现有的会话卡片调用入口；状态由一个对象持有。
get_thinking_queue = _notifications.queue
remove_thinking_queue = _notifications.forget
_THINKING_QUEUES = _notifications.queues
_pending_global_mcp_actions = _notifications.cards
_stash_global_mcp_action = _notifications.stash
_pop_global_mcp_action = _notifications.pop

logger = logging.getLogger("chat")

router = APIRouter(prefix="/api/projects/{project_id}/chat", tags=["chat"])

# 全局聊天路由（不需要 project_id）
global_chat_router = APIRouter(prefix="/api/chat", tags=["global-chat"])


async def _group_project(project_id):
    project = await project_repo.get_project(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")
    return project, await _build_project_context(project_id, project)


def _board_hooks():
    return board_discussion.BoardHooks(db, _load_blackboard, _save_blackboard, _save_chat_message,
                                      _pm_route_topic, _pm_decide, _pm_call_agent_stream)


def _group_board_generator(project_id: str, project: dict, req: GroupBoardRequest):
    return board_discussion.fixed_rounds(project_id, project, req, _board_hooks())


def _group_board_pm_generator(project_id: str, project: dict, req: GroupBoardRequest):
    return board_discussion.moderated(project_id, project, req, _board_hooks())


async def _ensure_session_exists(session_id: str, project_id: Optional[str], title: str = "新对话") -> None:
    """确保 session 记录存在，不存在则创建"""
    await chat_recording.ensure_session(db, session_id, project_id, title)


async def _update_session_title_if_needed(session_id: str, first_message: str) -> None:
    """若会话标题仍是默认值，用首条用户消息前30字更新"""
    await chat_recording.title_if_default(db, session_id, first_message)


async def _load_session_history(session_id: str, project_id: str, limit: int = 30) -> list:
    return await chat_media.load_history(db, session_id, project_id, limit)


async def _build_project_context(project_id: str, project: dict) -> dict:
    return await project_context.build(db, project_id, project)


async def _parse_and_execute_action(project_id: str, project: dict, response: str) -> Optional[Dict]:
    from actions.legacy_chat import create_legacy_action
    return await execute_legacy_action(project_id, response, create_legacy_action)


async def _copy_global_session_to_project(global_session_id: str, project_id: str) -> None:
    """把全局 chat session 的消息复制一份到新建项目，作为「项目创建记录」"""
    count = await chat_recording.copy_global_history(db, global_session_id, project_id)
    if count:
        logger.info("全局创建对话已复制到项目 %s（%d 条消息）", project_id, count)


def _get_store():
    return db


def _save_message_at_call(*args, **kwargs):
    return _save_chat_message(*args, **kwargs)


async def _chat_via_legacy(project_id, project, project_context, req):
    data = await message_replies.legacy_reply(
        project_id, project, project_context, req, parse_action=_parse_and_execute_action,
        save_images=_save_images, save_message=_save_chat_message,
    )
    return ChatResponse(**data)


async def _chat_via_agent(project_id, project, project_context, req):
    data = await message_replies.project_reply(
        project_id, project, project_context, req, load_history=_load_session_history,
        save_images=_save_images, save_message=_save_chat_message,
    )
    return ChatResponse(**data)


async def _global_chat_via_agent(req):
    data, thinking = await message_replies.global_reply(db, req, _THINKING_QUEUES)
    return GlobalChatResponse(**data), thinking


def _assistant_stream_generator(req, project_id: str, project=None, project_context=None):
    hooks = streaming.StreamHooks(
        load_history=_load_session_history, save_message=_save_chat_message, expand_files=_expand_file_refs,
        handle_path=_detect_and_handle_path, open_project=_detect_open_project, new_h5_project=_detect_new_h5_project,
        mcp_status=_stream_mcp_status_events, pop_card=_pop_global_mcp_action,
        start_task=_cli_task_add, finish_task=_cli_task_finish, tool_labels=_TOOL_LABELS_PY,
    )
    return streaming.generate(db, hooks, req, project_id, project, project_context)


def _chat_stream_generator(project_id: str, project: dict, project_context: dict, req: ChatRequest):
    return _assistant_stream_generator(req, project_id, project, project_context)


def _global_chat_stream_generator(req: GlobalChatRequest):
    return _assistant_stream_generator(req, "__global__")


async def _save_chat_message(
    project_id: str,
    role: str,
    content: str,
    action: dict = None,
    images: list = None,       # base64 data URL 列表（原始图片）
    saved_urls: list = None,   # 已保存的图片 URL 列表（优先使用，避免重复保存）
    session_id: str = "default",  # v0.20 多会话
    thinking: list = None,     # v0.20 思考步骤 [{tool, args_hint, summary}, ...]
    turn_id: Optional[str] = None,  # 本轮对话 ID：trace 页面靠它把消息和 LLM/工具调用 JOIN 起来
    speaker: Optional[str] = None,  # 多 Agent 群聊：发言人（user / DevAgent / ...）
    kind: Optional[str] = None,     # 多 Agent 群聊：消息类型（message / utterance / system）
):
    return await message_recording.record_message(
        db, _save_images, _snapshot_llm_meta, project_id, role, content, action=action, images=images,
        saved_urls=saved_urls, session_id=session_id, thinking=thinking, turn_id=turn_id, speaker=speaker, kind=kind,
    )


# 旧调用方从 api.chat 导入处理器；项目和全局各自保留原有路由匹配顺序。
group_chat, group_chat_all, group_board = group_messages.register_project(
    router, get_store=_get_store, group_project=_group_project, save_message=_save_message_at_call,
    fixed_rounds=_group_board_generator, moderated=_group_board_pm_generator,
)
router.include_router(blackboard_router)
chat_with_ai, chat_stream = project_messages.register(
    router, get_store=_get_store, build_context=lambda *args: _build_project_context(*args),
    agent_reply=_chat_via_agent, legacy_reply=_chat_via_legacy, stream=_chat_stream_generator,
)
(confirm_generate_image, confirm_generate_video, video_request_status,
 confirm_create_bug, confirm_close_requirement, confirm_create_requirement,
 save_chat_to_repo, patch_message_action_state) = confirmations.register_project(router, _get_store)
router.include_router(project_cli_task_reads)
cancel_cli_task = cli_cancellation.register_project(router, _cancel_cli_task_impl)
router.include_router(project_session_lists)
router.include_router(project_session_creation)
router.include_router(project_session_deletion)
router.include_router(project_session_messages)
router.include_router(project_trace_router)
router.include_router(project_history_router)
upload_chat_attachment, get_all_ticket_conversations, get_ticket_conversations = conversation_files.register(router, _get_store)
mcp_action_callback = mcp_callbacks.register_project(
    router, get_store=_get_store, control=_mcp_requirement_control,
    project_card=_mcp_project_card, save_message=_save_message_at_call,
)
router.include_router(environment_router)

global_chat_router.include_router(global_cli_task_reads)
global_cancel_cli_task = cli_cancellation.register_global(global_chat_router, _cancel_cli_task_impl)
global_group_chat = group_messages.register_global(global_chat_router, _save_message_at_call)
global_local_preview = local_preview.register(global_chat_router, _get_store)
global_chat_stream, global_chat_with_ai = global_messages.register_messages(
    global_chat_router, stream=_global_chat_stream_generator, reply=_global_chat_via_agent,
    save_message=_save_message_at_call, copy_history=_copy_global_session_to_project,
)
global_chat_router.include_router(global_session_lists)
global_chat_router.include_router(global_session_creation)
global_chat_router.include_router(global_session_deletion)
global_chat_router.include_router(global_session_messages)
global_chat_router.include_router(global_trace_router)
global_chat_thinking_stream = global_messages.register_thinking(global_chat_router, _notifications.open_reader)
global_mcp_action = mcp_callbacks.register_global(global_chat_router, _stash_global_mcp_action)
global_confirm_generate_video, global_video_status, confirm_create_project, install_local_skill = confirmations.register_global(global_chat_router, _get_store)
get_projects_brief = global_messages.register_project_list(global_chat_router, _get_store)
