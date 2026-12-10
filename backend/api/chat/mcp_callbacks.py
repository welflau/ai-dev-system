"""聊天工具回调：准备或送达确认卡片。"""
import logging
from fastapi import HTTPException

from events import event_manager
from repositories import projects as project_repo
from services.chat import mcp_cards
from .payloads import _GlobalMcpActionRequest, _McpActionRequest

logger = logging.getLogger("chat")


def register_global(router, stash):
    @router.post("/mcp-action")
    async def global_mcp_action(req: _GlobalMcpActionRequest):
        """CLI / ads-data MCP 回调：生成全局确认卡草稿（不落库）。

        全局聊天没有项目 SSE。先暂存 action，流式结束时由 generator 补发。
        """
        action_name = (req.action or "").lower().strip()
        data = dict(req.data or {})
        if action_name == "generate_video":
            # 即时生视频：同样只暂存参数卡，流式结束时补发
            from chat_video import normalize_options
            opts = normalize_options(data)
            if not opts["prompt"]:
                return {"status": "error", "message": "视频画面描述不能为空"}
            card = {"type": "generate_video", **opts}
            stash(req.session_id, card)
            return {"status": "ok", "action": card}
        if action_name != "confirm_project":
            logger.warning("global_mcp_action: 未知 action=%s", action_name)
            return {"status": "no_action", "reason": f"unknown action: {action_name}"}

        traits = data.get("traits") or []
        if isinstance(traits, str):
            data["traits"] = [t.strip() for t in traits.replace("，", ",").split(",") if t.strip()]

        from project_draft import prepare
        result = await prepare(data)
        if not result.success:
            return {"status": "error", "message": result.error or "确认卡片生成失败"}
        stash(req.session_id, result.data)
        return {"status": "ok", "action": result.data}

    return global_mcp_action


def register_project(router, *, get_store, control, project_card, save_message):
    @router.post("/mcp-action")
    async def mcp_action_callback(project_id: str, req: _McpActionRequest):
        """生成确认卡并推送；仅既有暂停、恢复操作直接运行。"""
        db = get_store()
        if not await project_repo.project_exists(db, project_id):
            raise HTTPException(404, "项目不存在")
        name = (req.action or "").lower().strip()
        if name in ("pause_requirement", "pause_requirements_batch", "resume_requirement"):
            return await control(project_id, name, req.data)
        if name == "confirm_project":
            result = await project_card(req.data)
        else:
            try:
                result = await mcp_cards.draft(db, project_id, name, req.data)
            except mcp_cards.MissingTitle as exc:
                raise HTTPException(400, str(exc)) from exc
        if "action" not in result:
            return result
        return await mcp_cards.deliver(db, project_id, result["action"], save_message, event_manager)

    return mcp_action_callback
