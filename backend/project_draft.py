"""项目确认草稿：本地目录只读探测，与是否启动 HTTP 服务无关。"""
import os
from typing import Any, Dict, List

from actions.base import ActionResult
from database import db
from git_manager import git_manager
from repositories import projects
from services.project_scan import inspect_directory


async def scan_for_card(path):
    try:
        existing = await projects.by_repo_path(db, path)
        if existing:
            return {"already_exists": True, "project_id": existing["id"], "project_name": existing["name"], "path": path}
        return await inspect_directory(path, git_manager)
    except Exception:
        return {"project_name": os.path.basename(path)}


def missing_create_traits(traits: List[str]) -> List[str]:
    """新建项目缺哪些必填维度。视频/内容管线不要求 platform:*。"""
    cleaned = [str(t).strip() for t in (traits or []) if str(t).strip()]
    has_platform = any(t.startswith("platform:") for t in cleaned)
    has_category = any(t.startswith("category:") for t in cleaned)
    is_video = "category:video" in cleaned or "pipeline:video" in cleaned
    is_content = "category:content" in cleaned or "pipeline:content" in cleaned
    missing: List[str] = []
    if not cleaned:
        if not is_video:
            missing.append("platform:*")
        missing.append("category:*")
        return missing
    if not has_category:
        missing.append("category:*")
    if not has_platform and not is_video and not is_content:
        missing.append("platform:*")
    if "category:game" in cleaned and not any(t.startswith("engine:") for t in cleaned):
        missing.append("engine:*")
    return missing


async def prepare(context: Dict[str, Any]) -> ActionResult:
    name = (context.get("name") or "").strip()
    local_path = (context.get("local_path") or "").strip()
    mode = (context.get("mode") or "").strip() or None
    git_remote_url = (context.get("git_remote_url") or "").strip()
    description = (context.get("description") or "").strip()
    tech_stack = (context.get("tech_stack") or "").strip()
    local_repo_path = (context.get("local_repo_path") or "").strip()
    traits_raw = context.get("traits") or []
    preset_id = (context.get("preset_id") or "").strip() or None

    # ── 场景1：打开本地目录 ──────────────────────────
    if local_path:
        local_path = os.path.abspath(local_path)
        if not os.path.exists(local_path):
            return ActionResult(success=False, error=f"路径不存在: {local_path}")
        if not os.path.isdir(local_path):
            return ActionResult(success=False, error=f"路径不是目录: {local_path}")

        scan = await scan_for_card(local_path)

        # 如果已有项目，直接返回切换指令
        if scan.get("already_exists"):
            return ActionResult(
                success=True,
                data={
                    "type": "switch_project",
                    "project_id": scan["project_id"],
                    "project_name": scan["project_name"],
                    "message": f"项目「{scan['project_name']}」已存在，正在切换…",
                },
            )

        return ActionResult(
            success=True,
            data={
                "type": "confirm_project",
                "name": name or scan.get("project_name", os.path.basename(local_path)),
                "git_remote_url": scan.get("git_remote_url", ""),
                "description": description,
                "tech_stack": tech_stack or scan.get("tech_stack", ""),
                "local_repo_path": local_path,
                "traits": traits_raw or scan.get("traits", []),
                "preset_id": preset_id or scan.get("suggested_preset"),
                "mode": mode or scan.get("suggested_mode", "manual"),
                "extra_paths": scan.get("extra_paths", []),
                "engine_path": scan.get("engine_path"),
                "engine_path_warning": scan.get("engine_path_warning"),
                "root_vcs": scan.get("root_vcs", "none"),
                "p4_info": scan.get("p4_info"),
                "scan_result": scan,  # 完整扫描结果，供前端展示
                "recommended_packs": _get_recommended_packs(traits_raw or scan.get("traits", [])),
            },
        )

    # ── 场景2：新建项目（原有逻辑）───────────────────
    if not name:
        return ActionResult(success=False, error="项目名称不能为空")

    traits = [str(t).strip() for t in traits_raw if str(t).strip()]
    missing = missing_create_traits(traits)
    if missing:
        return ActionResult(
            success=False,
            error=(
                f"traits 缺必填维度：{', '.join(missing)}。"
                "软件/游戏项目需要 platform:* + category:*；"
                "AI 视频/漫剧用 category:video + pipeline:video 即可，不要加 platform:web。"
            ),
        )

    return ActionResult(
        success=True,
        data={
            "type": "confirm_project",
            "name": name,
            "git_remote_url": git_remote_url,
            "description": description,
            "tech_stack": tech_stack,
            "local_repo_path": local_repo_path,
            "traits": traits,
            "preset_id": preset_id,
            "mode": mode or "auto",
            "extra_paths": [],
            "recommended_packs": _get_recommended_packs(traits),
        },
    )


def _get_recommended_packs(traits: list) -> list:
    """返回推荐 Pack 的完整元数据列表（供前端渲染选择卡片）。"""
    try:
        from repositories.pack_catalog import get_recommended_packs, list_packs
        recommended_names = get_recommended_packs(traits)
        all_packs = {p["name"]: p for p in list_packs()}
        result = []
        for name in recommended_names:
            meta = all_packs.get(name, {})
            result.append({
                "name": name,
                "display_name": meta.get("display_name", name),
                "description": meta.get("description", ""),
                "tags": meta.get("tags", []),
                "contains": meta.get("contains", []),
                "targets": meta.get("targets", []),
                "selected": True,  # 推荐默认勾选
            })
        return result
    except Exception:
        return []
