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
    ConfirmGenerateVideoRequest,
    ConfirmRequirementRequest,
    InstallLocalSkillRequest,
    SaveToRepoRequest,
)


async def _confirm_video(project_scope: str, req: ConfirmGenerateVideoRequest) -> dict:
    """生视频确认卡点「生成」：入队并在后台生成，不在这次请求里等结果。"""
    from chat_video import CardConflict, CardMissing, request_id_of, request_video
    try:
        tag = await request_video(
            prompt=req.prompt, provider=req.provider, duration=req.duration,
            aspect_ratio=req.aspect_ratio, resolution=req.resolution, use_image=req.use_image,
            project_id=project_scope, session_id=req.session_id, message_id=req.message_id,
        )
    except CardMissing as exc:
        raise HTTPException(404, str(exc)) from exc
    except CardConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"tag": tag, "request_id": request_id_of(tag), "message": "生视频请求已入队"}


async def _video_status(store, request_id: str, project_scope: str) -> dict:
    """任务状态：全局聊天按空 project_id 查，项目聊天按项目 id 查。"""
    from chat_video import get_request, public_status
    row = await get_request(store, request_id)
    if not row or (row["project_id"] or "") != project_scope:
        raise HTTPException(404, "没有这个生视频任务")
    return public_status(row)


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

    @router.post("/confirm-generate-video")
    async def confirm_generate_video(project_id: str, req: ConfirmGenerateVideoRequest):
        """用户在生视频确认卡上点「生成」后入队"""
        return await _confirm_video(project_id, req)

    @router.get("/video-requests/{request_id}")
    async def video_request_status(project_id: str, request_id: str):
        """聊天即时生视频任务的状态（刷新后恢复占位 / 结果用）"""
        return await _video_status(get_store(), request_id, project_id)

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
        confirm_generate_video,
        video_request_status,
        confirm_create_bug,
        confirm_close_requirement,
        confirm_create_requirement,
        save_chat_to_repo,
        patch_message_action_state,
    )


def register_global(router, get_store=None):
    @router.post("/confirm-generate-video")
    async def global_confirm_generate_video(req: ConfirmGenerateVideoRequest):
        """全局聊天里点生视频确认卡的「生成」"""
        return await _confirm_video("", req)

    @router.get("/video-requests/{request_id}")
    async def global_video_request_status(request_id: str):
        return await _video_status(get_store(), request_id, "")

    @router.post("/confirm-create-project")
    async def confirm_create_project(req: ConfirmCreateProjectRequest):
        """用户点击"确认创建"按钮后真正落库创建项目。"""
        result = await server_action("create_project").run(req.model_dump())
        if not result.success:
            raise HTTPException(400, result.data.get("message") or result.error or "创建失败")
        return result.data

    @router.post("/install-local-skill")
    async def install_local_skill(req: InstallLocalSkillRequest):
        """把本地目录装成 Skill（MCP 工具经此转发，文件写在 backend 进程内）。"""
        from skill_install import install_local_skill_impl
        result = await install_local_skill_impl(req.source_path, req.scope, req.name, req.overwrite)
        if not result.get("ok"):
            raise HTTPException(400, result.get("error") or "安装失败")
        return {"ok": True, "dir_name": result["dir_name"], "scope": result["scope"],
                "name": result["name"], "already_installed": bool(result.get("already_installed")),
                "message": result.get("message") or "已安装"}

    return global_confirm_generate_video, global_video_request_status, confirm_create_project, install_local_skill
