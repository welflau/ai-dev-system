"""用户确认卡片后执行的写操作。"""
import git_manager
from fastapi import HTTPException
from actions.host_operations import server_action
from repositories import chat_recording, projects as project_repo, requirement_lifecycle
from services.chat import confirmed_writes
from .payloads import (
    ActionStatePatchRequest,
    ConfirmBugRequest,
    ConfirmCloseRequirementRequest,
    ConfirmCreateProjectRequest,
    ConfirmGenerateImageRequest,
    ConfirmRequirementRequest,
    SaveToRepoRequest,
)


def register_project(router, get_store):
    @router.post("/confirm-generate-image")
    async def confirm_generate_image(project_id: str, req: ConfirmGenerateImageRequest):
        """用户确认后将生图请求入队"""
        if not req.prompt.strip():
            raise HTTPException(400, "prompt 不能为空")
        from image_processor import request_image
        from repositories.image_requests import CardConflict, CardMissing
        try:
            tag = await request_image(
                prompt=req.prompt,
                project_id=project_id,
                engine=req.engine,
                aspect_ratio=req.aspect_ratio,
                image_size=req.image_size,
                requester="chat",
                session_id=req.session_id,
                message_id=req.message_id, confirm_card=True,
            )
        except CardMissing as exc:
            raise HTTPException(404, str(exc)) from exc
        except CardConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"tag": tag, "message": "生图请求已入队"}

    @router.post("/confirm-create-bug")
    async def confirm_create_bug(project_id: str, req: ConfirmBugRequest):
        """用户确认后真正创建 BUG 并触发修复工作流"""
        db = get_store()
        project = await project_repo.get_project(db, project_id)
        if not project:
            raise HTTPException(404, "项目不存在")
        if req.priority not in ("critical", "high", "medium", "low"):
            raise HTTPException(400, "priority 无效")

        return await confirmed_writes.create_bug(db, project_id, req)

    @router.post("/confirm-close-requirement")
    async def confirm_close_requirement(project_id: str, req: ConfirmCloseRequirementRequest):
        """用户在确认卡片上点「确认关闭」后执行真正的关闭"""
        db = get_store()
        if not await project_repo.project_exists(db, project_id):
            raise HTTPException(404, "项目不存在")
        try:
            return await requirement_lifecycle.close_confirmed(db, project_id, req.requirement_id, req.reason)
        except (requirement_lifecycle.RequirementNotFound, requirement_lifecycle.TerminalRequirement) as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.post("/confirm-create-requirement")
    async def confirm_create_requirement(project_id: str, req: ConfirmRequirementRequest):
        """用户确认后真正创建需求"""
        db = get_store()
        project = await project_repo.get_project(db, project_id)
        if not project:
            raise HTTPException(404, "项目不存在")

        # 将图片 URL 以 Markdown 形式追加到描述末尾
        description = req.description
        if req.images:
            img_md = "\n\n" + "\n\n".join(
                f"![截图 {i+1}]({url})" for i, url in enumerate(req.images)
            )
            description = description + img_md
        from requirement_submission import from_chat
        from repositories.requirement_intake import DraftConflict
        try:
            return await from_chat(db, project_id, req.title, description, req.priority, paused=req.paused,
                                   message_id=req.source_message_id, session_id=req.source_session_id,
                                   material_ids=req.material_ids or ())
        except DraftConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.post("/save-to-repo")
    async def save_chat_to_repo(project_id: str, req: SaveToRepoRequest):
        """将聊天内容保存为文件到项目 Git 仓库"""
        db = get_store()
        project = await project_repo.get_project(db, project_id)
        if not project:
            raise HTTPException(404, "项目不存在")

        return await confirmed_writes.save_document(git_manager.git_manager, project_id, project, req)

    @router.patch("/messages/{message_id}/action-state")
    async def patch_message_action_state(
        project_id: str, message_id: str, req: ActionStatePatchRequest,
    ):
        """更新某条聊天消息的 action_state（pending→executed / cancelled）
        用于卡片点击幂等：刷新后前端看到 state=executed 就渲染历史摘要而非可点按钮。
        """
        db = get_store()
        outcome = await chat_recording.acknowledge_card(db, project_id, message_id, req.state, req.result)
        if outcome == "missing":
            raise HTTPException(404, "消息不存在")
        if outcome == "conflict":
            raise HTTPException(409, "卡片已处理，请刷新后重试")
        return {"ok": True, "message_id": message_id, "state": req.state}

    return (
        confirm_generate_image,
        confirm_create_bug,
        confirm_close_requirement,
        confirm_create_requirement,
        save_chat_to_repo,
        patch_message_action_state,
    )


def register_global(router):
    @router.post("/confirm-create-project")
    async def confirm_create_project(req: ConfirmCreateProjectRequest):
        """用户点击"确认创建"按钮后真正落库创建项目。"""
        result = await server_action("create_project").run(req.model_dump())
        if not result.success:
            raise HTTPException(400, result.data.get("message") or result.error or "创建失败")
        return result.data

    return confirm_create_project
