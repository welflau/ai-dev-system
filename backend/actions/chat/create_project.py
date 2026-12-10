"""
CreateProjectAction — 真正创建项目（clone/init Git + 写库 + 异步跑 roadmap）

与 ConfirmProjectAction 的区别：
- ConfirmProjectAction 只生成草稿卡片，不碰 Git、不碰数据库
- CreateProjectAction 直接 Git clone/init + INSERT projects + 调度 roadmap 生成

调用来源（P1 迁移期）：
1. 旧 [ACTION:CREATE_PROJECT] 路径（chat.py:_execute_create_project wrapper 调用）
2. P2 新增的 /api/chat/confirm-create-project 端点（用户确认后）

不对 LLM 暴露为 tool —— LLM 只应调用 confirm_project 产草稿让用户审核。
"""
import asyncio
import json
import shutil
from git_policy import new_policy
import runtime_facade
from pathlib import Path
import logging
import os
import re
from typing import Any, Dict, Optional

from actions.base import ActionBase, ActionResult
from repositories import projects, system_settings
from git_manager import git_manager
from database import db
from utils import generate_id, now_iso

logger = logging.getLogger("actions.chat.create_project")


def _prepare_repository(*args, **kwargs):
    """转发 services.project_repository_setup._prepare_repository。

    动作（L3）不能静态导入 services（L1，跨层律），经 L0 门面 runtime_facade 取；
    这里保留本模块内的同名入口，调用方和测试不用改。
    """
    return runtime_facade.project_repository_setup()._prepare_repository(*args, **kwargs)


class CreateProjectAction(ActionBase):

    @property
    def name(self) -> str:
        return "create_project"

    @property
    def description(self) -> str:
        return "真正创建项目：Git clone/init + INSERT projects + 异步跑 roadmap 生成"

    @property
    def tool_schema(self) -> Dict[str, Any]:
        # 内部 Action，不对 LLM 暴露；ChatAssistantAgent 只注册 confirm_project。
        # 此 schema 保留只是为了接口一致，P2 接入 tool_use 时会从 action_classes 里排除本项。
        return {
            "name": self.name,
            "description": "（内部用）实际落库创建项目——LLM 不应直接调用，应通过 confirm_project 让用户确认。",
            "input_schema": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "tech_stack": {"type": "string"},
                    "git_remote_url": {"type": "string"},
                    "local_repo_path": {"type": "string"},
                },
                "required": ["name"],
            },
        }

    async def run(self, context: Dict[str, Any]) -> ActionResult:
        name = (context.get("name") or "").strip()
        description = (context.get("description") or "").strip()
        tech_stack = (context.get("tech_stack") or "").strip()
        git_remote_url = (context.get("git_remote_url") or "").strip()
        local_repo_path = (context.get("local_repo_path") or "").strip()

        # v0.17 traits 字段：
        #   traits: List[str]，可空（向后兼容，但会打 warning）
        #   preset_id: Optional[str]
        #   traits_confidence: Dict，默认记用户来源
        traits = context.get("traits") or []
        if not isinstance(traits, list):
            traits = []
        traits = [str(t).strip() for t in traits if str(t).strip()]
        preset_id = (context.get("preset_id") or "").strip() or None

        # traits_confidence：如果是用户确认的（从 confirm_project 过来），全部 source=user_declared
        traits_confidence = context.get("traits_confidence") or {
            t: {"score": 1.0, "source": "user_declared" if preset_id is None else "preset",
                "evidence": f"preset:{preset_id}" if preset_id else "user confirmed in chat"}
            for t in traits
        }

        if not name:
            return ActionResult(success=False, data={"type": "error", "message": "项目名称不能为空"})
        if not traits:
            logger.warning("创建项目 '%s' 时 traits 为空 — 后续 skill/SOP 匹配会退化为通用流程", name)

        project_id = generate_id("PRJ")
        registered = False
        try:
            now = now_iso()
            path = await _workspace_path(git_manager, db, project_id, name, local_repo_path)
            repo_path = str(path)
            policy = new_policy(path, git_remote_url, manual=context.get("mode") == "manual")
            setup = await _prepare_repository(git_manager, project_id, path, name, description,
                                              git_remote_url, bool(local_repo_path), policy=policy)

            # 写入数据库
            proj_data = {
                "id": project_id,
                "name": name,
                "description": description,
                "status": "active",
                "tech_stack": tech_stack,
                "config": "{}",
                "git_repo_path": repo_path,
                "git_remote_url": git_remote_url,
                "traits": json.dumps(traits, ensure_ascii=False),
                "traits_confidence": json.dumps(traits_confidence, ensure_ascii=False),
                "preset_id": preset_id,
                **policy.fields(),
                "extra_paths": json.dumps(context.get("extra_paths", []), ensure_ascii=False),
                "created_at": now,
                "updated_at": now,
            }
            await projects.add_workspace(db, proj_data)
            registered = True

            logger.info("AI助手创建项目完成: %s (%s)", name, project_id)

            ucp_deploy = _deploy_ucp(repo_path, traits)
            _schedule_setup(project_id, name, description, traits, repo_path, tech_stack, git_remote_url,
                            context.get("selected_packs"))
            auto_next = await _first_project_card(project_id, name, description, traits, tech_stack, repo_path)

            data = {
                "type": "project_created",
                "project_id": project_id,
                "name": name,
                "description": description,
                "tech_stack": tech_stack,
                "git_remote_url": git_remote_url,
                "traits": traits,
                "preset_id": preset_id,
                "push_success": setup.pushed,
                "repo_setup": setup.status,
                "message": f"项目「{name}」已创建成功" + setup.message,
            }
            if auto_next:
                data["auto_next"] = auto_next
            if ucp_deploy is not None:
                data["ucp_deploy"] = ucp_deploy

            return ActionResult(success=True, data=data)

        except Exception as e:
            if not registered:
                git_manager.set_project_path(project_id, None)
            logger.exception("AI助手创建项目失败")
            return ActionResult(
                success=False,
                data={"type": "error", "message": f"创建项目失败: {str(e)}"},
            )


async def _workspace_path(manager, store, project_id, name, local_path):
    if local_path:
        return Path(os.path.abspath(local_path))
    try:
        default_dir = await system_settings.get(store, "projects_default_dir")
    except Exception:
        logger.warning("读取默认项目目录失败，使用内置位置", exc_info=True)
        default_dir = ""
    if not default_dir:
        return Path(manager._repo_path(project_id))
    leaf = re.sub(r'[<>:"/\\|?*]', '-', name).strip().rstrip(". ")
    if not leaf:
        raise ValueError("项目名称不能用作本地目录名")
    parent = Path(default_dir).resolve()
    path = (parent / leaf).resolve()
    if path.parent != parent:
        raise ValueError("项目目录超出默认项目位置")
    return path



def _deploy_ucp(repo_path, traits):
    # UE 项目：自动部署 UCP 插件到 Plugins/UnrealClientProtocol
    ucp_deploy = None
    try:
        from ue_ucp_deploy import deploy_ucp_to_project, is_ue_project_path
        if is_ue_project_path(repo_path, traits):
            ucp_deploy = deploy_ucp_to_project(repo_path)
    except Exception as e:
        logger.warning("UCP 自动部署异常: %s", e)
    return ucp_deploy


def _schedule_setup(project_id, name, description, traits, repo_path, tech_stack, git_remote_url, selected_packs):
    # 异步生成初版 Roadmap（fire-and-forget）
    from runtime_facade import plan_project_milestones
    asyncio.create_task(plan_project_milestones(project_id, name, description, store=db))

    # 自动安装 marketplace Skill（基于 traits 规则匹配，fire-and-forget）
    asyncio.create_task(_auto_install_skills(project_id, traits))

    # 自动安装 ConfigPack（CLI 配置文件，fire-and-forget）
    selected_packs = selected_packs or None  # 未指定时按 traits 推荐
    asyncio.create_task(_auto_install_packs(
        project_id, traits, repo_path,
        name, tech_stack, git_remote_url, selected_packs,
    ))


async def _first_project_card(project_id, name, description, traits, tech_stack, repo_path):
    # v0.19.1 对话一键流：UE 项目自动弹 propose 方案卡，持久化到项目聊天
    # 前端跳转到项目详情后，loadChatHistory 自然能拿到这条消息，无需前端再串 API。
    auto_next: Optional[Dict[str, Any]] = None
    from ue_ucp_deploy import is_ue_project_path
    is_ue_project = is_ue_project_path(repo_path, traits)
    if is_ue_project:
        try:
            from plugins.registry import require_action
            # P2 拆主环：经 L0 叶子门面动态取 api.chat 属性，
            # 兼容 monkeypatch（_test_turn_id.py 替换 _save_chat_message）。
            from runtime_facade import chat_api

            propose_result = await require_action("propose_ue_framework").run({
                "project_id": project_id,
            })
            if propose_result.success:
                intro = (
                    "✨ 检测到这是 UE 项目，已自动为你生成了框架方案。"
                    "请在下方卡片里确认引擎和模板后点「确认生成」。"
                )
                await chat_api()._save_chat_message(
                    project_id=project_id,
                    role="assistant",
                    content=intro,
                    action=propose_result.data,
                )
                auto_next = {
                    "type": "propose_ue_framework",
                    "project_id": project_id,
                    "persisted": True,
                    "reason": "UE 项目 onboarding：propose 卡片已持久化到项目聊天",
                }
            else:
                logger.warning(
                    "UE auto-propose failed for %s: %s",
                    project_id, propose_result.error or "unknown",
                )
        except Exception as e:
            logger.warning("UE auto-propose 异常: %s", e)
    else:
        try:
            from actions.chat.propose_project_icebreak import persist_project_icebreak
            auto_next = await persist_project_icebreak(
                project_id, name, description, traits, tech_stack, repo_path=repo_path,
            )
        except Exception as e:
            logger.warning("项目破冰写入失败: %s", e)
    return auto_next


# traits → marketplace skill 映射规则
_TRAIT_SKILL_MAP = {
    "engine:ue5":        ["unreal-cpp-dev", "unreal-editor-control"],
    "engine:ue4":        ["unreal-cpp-dev"],
    "framework:react":   ["react-dev"],
    "framework:fastapi": ["fastapi-dev"],
    "platform:web":      ["multi-search-engine"],
    "platform:wechat":   ["multi-search-engine"],
    "vcs:git":           ["git-workflow"],
}


async def _auto_install_skills(project_id: str, traits: list) -> None:
    """根据 traits 自动把匹配的 marketplace Skill 安装到项目 .Agent/skills/。"""
    marketplace_dir = Path(__file__).parent.parent.parent / "skills" / "marketplace"
    if not marketplace_dir.exists():
        return

    # 收集需要安装的 skill dir_names（去重）
    to_install: set = set()
    for trait in (traits or []):
        for skill_name in _TRAIT_SKILL_MAP.get(trait, []):
            src = marketplace_dir / skill_name
            if src.exists() and (src / "SKILL.md").exists():
                to_install.add(skill_name)

    if not to_install:
        return

    try:
        from actions.chat.load_skill import _get_project_agent_skills_dir
        agent_dir = await _get_project_agent_skills_dir(project_id)
        agent_dir.mkdir(parents=True, exist_ok=True)

        installed = []
        for skill_name in sorted(to_install):
            dst = agent_dir / skill_name
            if dst.exists():
                continue
            # 支持子文件夹：递归查找
            src = None
            for skill_md in marketplace_dir.rglob("SKILL.md"):
                if skill_md.parent.name == skill_name:
                    src = skill_md.parent
                    break
            if not src:
                logger.warning("auto-install: skill not found in marketplace: %s", skill_name)
                continue
            try:
                shutil.copytree(str(src), str(dst))
                installed.append(skill_name)
            except Exception as e:
                logger.warning("auto-install skill %s failed: %s", skill_name, e)

        if installed:
            logger.info("project=%s auto-installed skills: %s", project_id, installed)
    except Exception as e:
        logger.warning("_auto_install_skills failed for %s: %s", project_id, e)


async def _auto_install_packs(
    project_id: str,
    traits: list,
    repo_path: str,
    project_name: str,
    tech_stack: str,
    git_remote: str,
    selected_packs=None,
) -> None:
    """根据 traits（或用户选择）自动把 ConfigPack 安装到项目 CLI 配置目录。"""
    try:
        from pack_installer import install_packs, get_recommended_packs

        pack_names = selected_packs if selected_packs is not None else get_recommended_packs(traits)
        if not pack_names:
            return

        ctx = {
            "project_name": project_name or "",
            "repo_path": repo_path or "",
            "tech_stack": tech_stack or "",
            "git_remote": git_remote or "",
        }
        results = install_packs(pack_names, repo_path, ctx)

        installed_names = [r["pack_name"] for r in results if r.get("success")]
        if not installed_names:
            return

        # 记录到 project_packs 表
        now = now_iso()
        for r in results:
            if not r.get("success"):
                continue
            await db.insert("project_packs", {
                "id": generate_id("PKG"),
                "project_id": project_id,
                "pack_name": r["pack_name"],
                "installed_at": now,
                "targets": json.dumps(r.get("installed_targets", []), ensure_ascii=False),
            })

        # 更新 projects.installed_packs 冗余列
        await db.update(
            "projects",
            {"installed_packs": json.dumps(installed_names, ensure_ascii=False), "updated_at": now},
            "id = ?", (project_id,),
        )
        logger.info("project=%s auto-installed packs: %s", project_id, installed_names)
    except Exception as e:
        logger.warning("_auto_install_packs failed for %s: %s", project_id, e)
