"""创建项目：准备工作区、保存元数据、再启动路线图与欢迎卡。"""
import asyncio
import json
import logging
import os
from pathlib import Path

from git_manager import git_manager
from git_policy import new_policy
from services.project_repository_setup import _prepare_repository
from repositories import projects
from runtime_facade import chat_api
from services.milestone_planning import generate_roadmap
from project_icebreak import persist as write_icebreak
from ue_ucp_deploy import deploy_ucp_to_project, is_ue_project_path
from utils import generate_id, now_iso

logger = logging.getLogger(__name__)


def _auto_init_ads_dir(repo_path: str, project_name: str, traits: list) -> None:
    """新建项目时自动创建 .ads/ 目录结构（不覆盖已有文件）。"""
    ads_dir = Path(repo_path) / ".ads"
    (ads_dir / "rules").mkdir(parents=True, exist_ok=True)
    (ads_dir / "skills").mkdir(parents=True, exist_ok=True)

    # config.json（不存在才创建）
    cfg_file = ads_dir / "config.json"
    if not cfg_file.exists():
        cfg_file.write_text(json.dumps({
            "project_name": project_name,
            "traits": traits,
            "description": ""
        }, ensure_ascii=False, indent=2), encoding="utf-8")

    # rules/project-rules.md 模板（不存在才创建）
    rule_file = ads_dir / "rules" / "project-rules.md"
    if not rule_file.exists():
        rule_file.write_text(
            "---\nalwaysApply: true\npriority: medium\n"
            f"description: {project_name} 项目编码规范\n---\n\n"
            f"# {project_name} 项目规范\n\n<!-- 在这里写项目专属的编码规范 -->\n",
            encoding="utf-8"
        )


def _load_ads_config(repo_path: str) -> dict:
    """读取 {repo}/.ads/config.json，返回配置字典，不存在或解析失败返回 {}。"""
    cfg_file = Path(repo_path) / ".ads" / "config.json"
    if not cfg_file.exists():
        return {}
    try:
        return json.loads(cfg_file.read_text(encoding="utf-8")) or {}
    except (ValueError, OSError):
        return {}


async def _workspace(req, project_id):
    # 确定本地仓库路径
    if req.local_repo_path:
        repo_path = os.path.abspath(req.local_repo_path)
        git_manager.set_project_path(project_id, repo_path)
    else:
        repo_path = str(git_manager._repo_path(project_id))

    logger.info("创建项目: %s, 仓库路径: %s", req.name, repo_path)

    policy = new_policy(repo_path, req.git_remote_url)
    setup = await _prepare_repository(git_manager, project_id, Path(repo_path), req.name, req.description,
                                      req.git_remote_url, bool(req.local_repo_path), policy=policy)
    return repo_path, setup.pushed, policy


async def _configure_remotes(req, project_id):
    # 整理 git_remotes：优先用请求里的数组，否则从 git_remote_url 构造
    remotes_list = req.git_remotes or []
    if not remotes_list and req.git_remote_url:
        remotes_list = [{"name": "origin", "url": req.git_remote_url}]
    # 把所有 remote 注册到 git（本地 clone 场景已经有 origin，跳过已存在的）
    for r in remotes_list:
        rname, rurl = r.get("name", ""), r.get("url", "")
        if rname and rurl and rname != "origin":  # origin 已由 set_remote/clone 处理
            try:
                await git_manager.add_remote(project_id, rname, rurl)
            except Exception as e:
                logger.warning("注册 remote '%s' 失败（忽略）: %s", rname, e)

    # 从 git_remotes 推断 git_remote_url（取 origin，fallback 第一个）
    origin_url = req.git_remote_url or ""
    if not origin_url and remotes_list:
        origin_entry = next((r for r in remotes_list if r.get("name") == "origin"), remotes_list[0])
        origin_url = origin_entry.get("url", "")

    # push_remote 默认 "origin"
    git_manager.set_push_remote(project_id, "origin")
    return remotes_list, origin_url


def _metadata(req, project_id, now, repo_path, remotes_list, origin_url, config):
    # v0.17 Phase D：导入时带过来的 traits
    traits_list = list(req.traits or [])
    traits_conf = dict(req.traits_confidence or {})
    if traits_list and not traits_conf:
        # 用户从探测结果直接采纳 → 默认 source=file_detected
        traits_conf = {
            t: {"score": 0.9, "source": "file_detected", "evidence": "imported via detect-local"}
            for t in traits_list
        }
    configured = config.get("traits")
    if isinstance(configured, list):
        traits_list = list(dict.fromkeys([*traits_list, *(t for t in configured if isinstance(t, str))]))
    return {
        "id": project_id,
        "name": req.name,
        "description": req.description or str(config.get("description") or "")[:500],
        "status": "active",
        "tech_stack": req.tech_stack or "",
        "config": "{}",
        "git_repo_path": repo_path,
        "git_remote_url": origin_url,
        "git_remotes": json.dumps(remotes_list, ensure_ascii=False),
        "git_push_remote": "origin",
        "traits": json.dumps(traits_list, ensure_ascii=False),
        "traits_confidence": json.dumps(traits_conf, ensure_ascii=False),
        "preset_id": req.preset_id,
        "created_at": now,
        "updated_at": now,
    }



async def create(store, req):
    project_id, stamp = generate_id("PRJ"), now_iso()
    root, pushed, policy = await _workspace(req, project_id)
    remotes, origin = await _configure_remotes(req, project_id)
    config = await asyncio.to_thread(_load_ads_config, root)
    data = _metadata(req, project_id, stamp, root, remotes, origin, config if isinstance(config, dict) else {})
    data.update(policy.fields())
    await projects.add_workspace(store, data)
    traits = json.loads(data["traits"])
    try:
        await asyncio.to_thread(_auto_init_ads_dir, root, req.name, traits)
    except OSError:
        logger.warning("无法初始化项目 %s 的 .ads 目录", project_id, exc_info=True)
    deployment = None
    try:
        if await asyncio.to_thread(is_ue_project_path, root, traits):
            deployment = await asyncio.to_thread(deploy_ucp_to_project, root)
    except Exception:
        logger.warning("项目 %s 的 UCP 自动部署失败", project_id, exc_info=True)

    asyncio.create_task(generate_roadmap(project_id, req.name, data["description"], store=store))
    if not any(t.startswith("engine:ue") for t in traits):
        try:
            await write_icebreak(store, chat_api()._save_chat_message, project_id, req.name, data["description"],
                                 traits, req.tech_stack or "", repo_path=root)
        except Exception:
            logger.warning("项目 %s 已创建，欢迎卡写入失败", project_id, exc_info=True)
    response = {**data, "push_success":pushed}
    if deployment is not None:
        response["ucp_deploy"] = deployment
    return response
