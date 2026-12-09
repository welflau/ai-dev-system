"""
AI 自动开发系统 - 项目 API
"""
from . import environments, packs, inventory
import database
from services import project_documents, project_flow, project_pack_catalog, project_mcp_inventory, project_scan
import events
import git_manager as git_runtime
import json as _json
import os as _os
import re
import asyncio

from project_detection import detect_traits
from project_traits import matches
import config
from api import project_git, project_git_files
from services.project_git_workspace import ensure_git_path as _ensure_git_path
from api.project_git import (
    get_git_branches,
    get_git_branches_tree,
    switch_git_branch,
    merge_git_branches,
    set_git_remote,
    list_git_remotes,
    add_git_remote,
    delete_git_remote,
    set_push_remote,
    git_push_now,
    git_ensure_github_and_push,
)
from api.project_git_files import (
    get_git_tree,
    get_git_log,
    get_git_commit_detail,
    get_git_file,
    get_git_file_diff,
    get_project_screenshot,
    get_git_file_raw,
    get_git_diff,
)
from services import project_assembly, project_previews
from services import project_memories, project_creation
from services.project_creation import _auto_init_ads_dir, _load_ads_config
from repositories import memories as memory_repo
from repositories import requirements as requirement_repo
from services import project_skill_inventory, project_hook_inventory, project_rule_inventory
from services import project_agent_inventory, project_command_inventory
from runtime_facade import get_orchestrator, skill_catalog
from services.project_scan import git_remotes, visible_traits, inspect_directory, infer_tech_stack as _infer_tech_stack
from environment_state import project_environments
from runtime_facade import agents_deploy
import json
import logging
import os
from pathlib import Path
from fastapi import APIRouter, HTTPException, UploadFile, File, Request
from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any
from repositories import tickets as ticket_repo
from repositories import projects as project_repo
from runtime_facade import pack_manager
from repositories import pack_records, project_deletion
from database import db
from models import ProjectCreate, ProjectUpdate, RepoPathUpdate
from utils import generate_id, now_iso
from git_manager import git_manager
from config import settings

logger = logging.getLogger("api.projects")

router = APIRouter(prefix="/api/projects", tags=["projects"])


@router.get("/{project_id}/canvas")
async def get_project_canvas(project_id: str, ticket_id: str = None, include_history: bool = False):
    from services import project_canvas as canvas_service
    result = (await canvas_service.detail(db, project_id, ticket_id, include_history) if ticket_id
              else await canvas_service.overview(db, project_id, include_history))
    if result is None:
        raise HTTPException(404, "项目或工单不存在于所选范围")
    return result


@router.get("/{project_id}/canvas/attachments/{name}")
async def get_canvas_attachment(project_id: str, name: str, download: bool = False):
    from fastapi.responses import FileResponse
    from services import canvas_attachments as inputs
    project = await project_repo.find_repo_location(db, project_id)
    if project is not None:
        try:
            file = await asyncio.to_thread(inputs.document, {**project, "id":project_id}, name)
            if file:
                if download:
                    return FileResponse(file, filename=file.name, media_type="application/octet-stream")
                if file.suffix.lower() not in inputs.TEXT_TYPES:
                    raise HTTPException(415, "该附件请下载查看")
                return await asyncio.to_thread(inputs.preview, file)
        except (OSError, RuntimeError):
            pass
    raise HTTPException(404, "当前项目中找不到这个附件")


@router.get("/{project_id}/canvas/tickets/{ticket_id}/artifacts/{artifact_id}")
async def get_canvas_artifact(project_id: str, ticket_id: str, artifact_id: str, include_history: bool = False):
    from repositories import project_canvas as canvas_repo
    result = await canvas_repo.content(db, project_id, ticket_id, artifact_id, include_history)
    if result is None:
        raise HTTPException(404, "未找到这条产物登记")
    return result


def _get_store():
    return db


def _current_pack_manager():
    return pack_manager()

# 用户级 ConfigPack 端点涉及写 ~/.claude/ 等用户主目录，仅允许本机访问。
# ADS 服务 bind 0.0.0.0 且 CORS 全开，若不加限制，局域网/恶意网页可借此
# 改写用户全局 CLI 配置。localhost 的常见写法一并列入。
_LOCAL_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "::ffff:127.0.0.1"})


def _require_user_pack_access(request: Request) -> None:
    """用户级 ConfigPack 端点守卫：功能开关（默认关闭）+ 仅本机可访问。

    两层防护缺一不可：开关避免「不知情就启用高权限端点」，本机限制避免
    服务暴露在 0.0.0.0 时被远程/跨站调用。
    """
    if not settings.USER_PACK_INSTALL_ENABLED:
        raise HTTPException(
            status_code=403,
            detail="用户级 ConfigPack 安装未启用（USER_PACK_INSTALL_ENABLED=false）",
        )
    host = (request.client.host if request.client else "") or ""
    if host not in _LOCAL_HOSTS:
        raise HTTPException(
            status_code=403,
            detail=f"用户级 ConfigPack 端点仅允许本机访问（来源 {host!r}）",
        )


@router.post("")
async def create_project(req: ProjectCreate):
    """创建项目并返回已保存的配置。"""
    try:
        return await project_creation.create(db, req)
    except Exception as exc:
        logger.exception("创建项目失败")
        raise HTTPException(500, detail=f"创建项目失败: {exc}") from exc


@router.post("/analyze-docs")
async def analyze_docs(files: List[UploadFile] = File(...)):
    """读取上传的文档，用 LLM 提取项目信息"""
    from llm_client import llm_client
    return await project_documents.analyze(files, llm_client)


@router.post("/{project_id}/upload-docs")
async def upload_docs_to_project(project_id: str, files: List[UploadFile] = File(...)):
    """将文档写入项目仓库 docs/Design/ 目录并提交"""
    project = await project_repo.get_project(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")

    _ensure_git_path(project)

    from git_policy import policy_for
    return await project_documents.import_design_files(git_manager, project_id, files, policy=policy_for(project))


_PROJECT_PREVIEW_CACHE = {}
_PROJECT_PREVIEW_TTL = 60.0


def _preview_repo_path(project):
    _ensure_git_path(project)
    return project.get("git_repo_path") or git_manager._repo_path(project["id"])


async def _attach_project_preview_images(projects: list) -> list:
    return await project_previews.attach(
        db, projects, repo_path=_preview_repo_path, base=config.BASE_DIR,
        cache=_PROJECT_PREVIEW_CACHE, ttl=_PROJECT_PREVIEW_TTL,
    )


@router.get("")
async def list_projects():
    """获取项目列表（附带自动解析的项目预览图 `preview_image`）"""
    projects = await project_repo.list_workspaces(db)
    enriched = await _attach_project_preview_images(projects)
    return {"projects": enriched, "total": len(enriched)}


@router.get("/{project_id}")
async def get_project(project_id: str):
    """获取项目详情"""
    project = await project_repo.get_project(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")

    _ensure_git_path(project)

    # 附带统计信息
    req_count = await requirement_repo.count_for_project(db, project_id)
    ticket_stats = await ticket_repo.count_by_status(db, project_id)

    return {
        **project,
        "stats": {
            "requirements": req_count,
            "tickets": sum(row["count"] for row in ticket_stats),
            "ticket_by_status": {row["status"]: row["count"] for row in ticket_stats},
        },
        "git_repo_exists": git_manager.repo_exists(project_id),
    }


@router.put("/{project_id}")
async def update_project(project_id: str, req: ProjectUpdate):
    """更新项目"""
    project = await project_repo.get_project(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")

    update_data = {k: v for k, v in req.model_dump(exclude_unset=True).items() if v is not None}
    if update_data:
        update_data["updated_at"] = now_iso()
        await project_repo.update_fields(db, project_id, update_data)

        # 如果更新了 git_remote_url，同步到 GitManager 并更新 git_remotes 里的 origin 条目
        if "git_remote_url" in update_data and git_manager.repo_exists(project_id):
            try:
                new_url = update_data["git_remote_url"]
                await git_manager.set_remote(project_id, new_url)
                # 同步更新 git_remotes JSON 里 origin 的 url
                await project_repo.sync_current_origin(db, project_id, new_url)
            except Exception as e:
                logger.warning("同步 git remote 失败: %s", e)

    return await get_project(project_id)


@router.put("/{project_id}/repo-path")
async def update_project_repo_path(project_id: str, req: RepoPathUpdate):
    """修改项目本地仓库路径（敏感操作，独立端点）"""
    project = await project_repo.get_project(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")

    new_path = req.repo_path.strip()
    if not new_path:
        raise HTTPException(422, "路径不能为空")

    if not os.path.isdir(new_path):
        raise HTTPException(400, f"目录不存在，请确认路径正确：{new_path}")

    warning = None
    if not os.path.isdir(os.path.join(new_path, ".git")):
        warning = "目录存在但不是 Git 仓库"

    await project_repo.update_fields(db, project_id, {
        "git_repo_path": new_path,
        "updated_at": now_iso(),
    })

    git_manager.set_project_path(project_id, new_path)
    logger.info("项目 %s 本地路径已修改: %s → %s", project_id, project.get("git_repo_path"), new_path)

    result = await get_project(project_id)
    if warning:
        result["warning"] = warning
    return result


@router.delete("/{project_id}")
async def delete_project(project_id: str):
    """提交成功后才从调度器移除项目；失败可重试。"""
    try:
        deleted = await project_deletion.delete(db, project_id)
    except Exception as exc:
        logger.exception("项目 %s 级联删除失败", project_id)
        raise HTTPException(500, f"级联删除失败: {exc}") from exc
    if not deleted:
        raise HTTPException(404, "项目不存在")
    try:
        orch = get_orchestrator()
        active = orch._project_active.pop(project_id, set())
        orch._processing.difference_update(active)
    except Exception:
        logger.warning("项目已删除，但移除调度记录失败: %s", project_id, exc_info=True)
    return {"message": "项目已删除"}


# 保留已有 URL 和路由注册顺序。
router.include_router(project_git.router)
router.include_router(project_git_files.router)


# ==================== 环境管理 API ====================


get_project_environments, deploy_environment, stop_environment = environments.register_services(
    router,
    ensure_git_path=lambda project: _ensure_git_path(project),
    get_store=_get_store,
)


redirect_project_preview_root, serve_project_preview_asset = environments.register_preview(
    router,
    get_git=lambda: git_manager,
    ensure_git_path=lambda project: _ensure_git_path(project),
    get_store=_get_store,
)


@router.post("/detect-local")
async def detect_local_project(body: dict):
    """检测本地 Git 仓库信息"""

    local_path = body.get("local_path", "").strip()
    if not local_path:
        raise HTTPException(400, "本地路径不能为空")

    # 转换为绝对路径
    local_path = os.path.abspath(local_path)

    # 检查路径是否存在
    if not os.path.exists(local_path):
        raise HTTPException(404, f"路径不存在: {local_path}")

    # 检查是否是目录
    if not os.path.isdir(local_path):
        raise HTTPException(400, "路径必须是目录")

    return await project_scan.describe_local_project(local_path, git_manager, detect_traits)


# ==================== v0.17 Phase E：项目特征编辑 API ====================

class UpdateTraitsRequest(BaseModel):
    traits: List[str] = Field(default_factory=list, description="新的 traits 列表（完整覆盖）")
    preset_id: Optional[str] = Field(default=None, description="preset 名，可选")
    traits_confidence: Optional[Dict[str, Any]] = Field(default=None, description="每个 trait 的置信度（可选，不提供则按 source=manual_edit 补）")


def _load_valid_traits() -> set:
    """从 trait_taxonomy.yaml 加载所有合法的 trait 值"""
    try:
        import yaml
        tax_path = Path(__file__).resolve().parents[2] / "skills" / "rules" / "trait_taxonomy.yaml"
        if not _os.path.exists(tax_path):
            return set()
        with open(tax_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        valid = set()
        for dim_name, dim in data.items():
            if not isinstance(dim, dict) or "values" not in dim:
                continue
            for v in dim["values"]:
                valid.add(f"{dim_name}:{v}")
        return valid
    except Exception as e:
        logger.warning("加载 trait_taxonomy 失败: %s", e)
        return set()


def _normalize_trait(t: str) -> str:
    """容错：`multiplayer` → `multiplayer:true`，`genre:fps` 保持原样（由上层校验）"""
    t = t.strip()
    if ":" not in t:
        # 无 value 的 trait，猜测是 features 类型，补 :true
        return f"{t}:true"
    return t


@router.patch("/{project_id}/traits")
async def update_project_traits(project_id: str, req: UpdateTraitsRequest):
    """更新项目 traits + preset_id。

    v0.17 Phase E 的核心编辑端点。
    - 合法性校验：不在 taxonomy 里的 trait → warning 但允许（允许未来维度扩展的 heads-up）
    - 自动 normalize：`multiplayer` → `multiplayer:true`
    - 写库后自动失效 orchestrator 的 rules cache
    """
    # normalize
    normalized = [_normalize_trait(t) for t in req.traits if t.strip()]
    normalized = list(dict.fromkeys(normalized))  # 去重保序

    # 校验合法性
    valid_set = _load_valid_traits()
    unknowns = [t for t in normalized if valid_set and t not in valid_set]

    new_conf = await project_repo.replace_traits(db, project_id, normalized, req.traits_confidence, req.preset_id)
    if new_conf is None:
        raise HTTPException(404, "项目不存在")

    # 关键：失效 orchestrator 的 rules cache，下次工单流转会重算 SOP
    try:
        from orchestrator import orchestrator
        orchestrator.invalidate_project_rules(project_id)
    except Exception as e:
        logger.warning("invalidate orchestrator rules 失败: %s", e)

    return {
        "project_id": project_id,
        "traits": normalized,
        "preset_id": req.preset_id,
        "unknowns": unknowns,  # 不在 taxonomy 里的 trait（警告，不阻塞）
        "traits_confidence": new_conf,
    }


@router.get("/{project_id}/traits")
async def get_project_traits(project_id: str):
    """获取项目当前 traits + preset_id + confidence"""
    row = await project_repo.get_project(db, project_id)
    if not row:
        raise HTTPException(404, "项目不存在")
    traits = project_repo.trait_array(row.get("traits"))
    traits_confidence = project_repo.confidence_object(row.get("traits_confidence"))
    return {
        "project_id": row["id"],
        "project_name": row["name"],
        "traits": traits,
        "preset_id": row.get("preset_id"),
        "traits_confidence": traits_confidence,
    }

from .ue_config import UEConfigRequest, register_ue_config
from .assembly import PreviewAssemblyRequest, _match_traits_cfg, preview_assembly, router as assembly_router

get_project_ue_config, update_project_ue_config = register_ue_config(router, lambda: db)
router.include_router(assembly_router)


@router.get("/{project_id}/flow")
async def get_project_flow(project_id: str):
    """项目流程页：返回组合后的完整 SOP 阶段 + 各阶段工单/需求分布"""
    project = await project_repo.get_project(db, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")

    return await project_flow.stage_distribution(db, project_id, project)


# ==================== 记忆管理 API ====================

@router.get("/{project_id}/memory")
async def list_memory(
    project_id: str,
    query: str = "",
    type: str = "",
    limit: int = 50,
):
    """列出项目记忆（DB agent_memory + CLI ~/.codebuddy|~/.claude 文件记忆）。"""
    return await project_memories.panel(db, project_id, query, type, limit)


@router.delete("/{project_id}/memory/{memory_id}")
async def delete_memory(project_id: str, memory_id: str):
    """删除一条记忆（CLI 文件记忆只读，不可删）。"""
    if (memory_id or "").startswith("cli:"):
        raise HTTPException(400, "CLI 文件记忆为只读，请在对应 CLI 记忆目录中修改")
    await memory_repo.delete_visible(db, project_id, memory_id)
    return {"success": True, "id": memory_id}


# ==================== 快速打开目录 ====================

@router.post("/scan-directory")
async def scan_directory(body: dict):
    """
    扫描本地目录，识别项目信息（名称、技术栈、git、P4、引擎路径、traits）。
    用于 AI 助手「打开目录」快速创建项目。
    返回可直接用于创建项目的识别结果。
    """
    local_path = (body.get("path") or body.get("local_path") or "").strip()
    if not local_path:
        raise HTTPException(400, "路径不能为空")

    local_path = os.path.abspath(local_path)
    if not os.path.exists(local_path):
        raise HTTPException(404, f"路径不存在: {local_path}")
    if not os.path.isdir(local_path):
        raise HTTPException(400, "路径必须是目录")

    # 检查是否已是现有项目
    existing = await project_repo.by_repo_path(db, local_path)
    if existing:
        return {
            "already_exists": True,
            "project_id": existing["id"],
            "project_name": existing["name"],
            "path": local_path,
        }

    return await inspect_directory(local_path, git_manager)


@router.patch("/{project_id}/mode")
@router.patch("/{project_id}/git-policy")
async def update_project_mode(project_id: str, body: dict):
    """保存项目 Git 策略；旧客户端仍可发送 mode。"""
    from git_policy import GitPolicy, policy_for
    row = await project_repo.get_project(db, project_id)
    if not row:
        raise HTTPException(404, "项目不存在")
    current = policy_for(row)
    if "git_workflow" in body:
        workflow = body["git_workflow"]
    elif body.get("mode") in ("auto", "manual"):
        workflow = ("manual" if body["mode"] == "manual" else
                    current.workflow if current.commits else "local")
    else:
        raise HTTPException(400, "缺少有效的 Git 策略")
    push = body.get("git_auto_push", current.push if workflow == current.workflow else False)
    if workflow not in ("local", "managed", "manual") or not isinstance(push, bool):
        raise HTTPException(400, "无效的 Git 策略或推送设置")
    fields = GitPolicy(workflow, push and workflow != "manual").fields()
    await project_repo.update_fields(db, project_id, fields)
    return {"project_id": project_id, **fields}


@router.patch("/{project_id}/extra-paths")
async def update_extra_paths(project_id: str, body: dict):
    """更新项目多路径配置"""
    extra_paths = body.get("extra_paths", [])
    await project_repo.update_fields(database.db, project_id, {"extra_paths": _json.dumps(extra_paths, ensure_ascii=False)})
    return {"project_id": project_id, "extra_paths": extra_paths}


# ==================== ConfigPack 管理 ====================

get_pack_detail = packs.register_detail(router, pack_manager=_current_pack_manager)


# ── 用户级 ConfigPack（~/.{cli}/，无 project_id）────────────────────────────
# 静态路径声明在 /{project_id}/packs 之前，避免被动态参数吃掉。
# 用户级安装不写 ticket_logs（该表 project_id NOT NULL），只记 user_packs。
#
# 安全：4 个端点统一经 _require_user_pack_access（默认关闭 + 仅本机），
# pack_name 统一经 _validate_pack_name（禁止路径穿越/越界目录）。

def _validate_pack_name(pack_name: str) -> None:
    """只允许 config_packs 下的简单目录名，拒绝 .. / 绝对路径 / 分隔符。"""
    if not pack_manager().valid_name(pack_name):
        raise HTTPException(400, f"非法 Pack 名称: {pack_name!r}")


(
    get_user_packs, get_user_available_packs,
    install_pack_for_user, uninstall_user_pack_record,
) = packs.register_user(
    router,
    pack_manager=_current_pack_manager,
    require_user_access=_require_user_pack_access,
    validate_pack_name=_validate_pack_name,
    get_store=_get_store,
)


get_project_packs, get_available_packs = packs.register_project(router, pack_manager=_current_pack_manager, get_store=_get_store)


(
    get_project_agents_all, get_project_skills_all, get_project_commands_all, get_project_mcp_all,
    warmup_project_mcp, get_project_rules_all, get_project_hooks_all,
) = inventory.register(router, pack_manager=_current_pack_manager, get_store=_get_store)


install_pack_for_project, uninstall_pack_record = packs.register_installation(router, pack_manager=_current_pack_manager, get_store=_get_store)
