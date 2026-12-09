"""
Skills API
  GET    /api/skills                                          — 全局 Skill 列表（含 DB 覆盖后的状态）
  POST   /api/skills/{skill_id}/enable                        — 全局开启某 Skill
  POST   /api/skills/{skill_id}/disable                       — 全局关闭某 Skill
  DELETE /api/skills/{skill_id}/override                      — 删除全局覆盖，恢复 skills.json 默认值
  GET    /api/projects/{project_id}/skills                    — 项目可用 Skill 列表（全局 + 自定义，含启用状态）
  POST   /api/projects/{project_id}/skills/{skill_id}/enable  — 项目级启用
  POST   /api/projects/{project_id}/skills/{skill_id}/disable — 项目级禁用
  DELETE /api/projects/{project_id}/skills/{skill_id}         — 删除项目覆盖，恢复全局默认
  POST   /api/projects/{project_id}/skills/upload             — 上传自定义 Skill (.md)
  DELETE /api/projects/{project_id}/skills/custom/{skill_id}  — 删除自定义 Skill
"""
import re as _re
import shutil
import logging
import re
from pathlib import Path
from fastapi import APIRouter, HTTPException, UploadFile, File
from repositories import projects as project_repo
from database import db
from repositories import skill_settings
from runtime_facade import skill_catalog
from services import custom_skills
from services.custom_skills import _extract_skill_name
from services import skill_setting_views

_CUSTOM_SKILLS_DIR = Path(__file__).parent.parent / "data" / "project_skills"

logger = logging.getLogger("api.skills")

router = APIRouter(tags=["skills"])


# ── 全局 Skill 配置 ──────────────────────────────────────────────────────────

@router.get("/api/skills/ping")
async def skills_ping():
    return {"pong": True, "has_marketplace": True}

@router.get("/api/skills")
async def list_global_skills():
    return skill_setting_views.global_view(skill_catalog(), await skill_settings.global_overrides(db))


@router.post("/api/skills/{skill_id}/enable")
async def global_enable_skill(skill_id: str):
    """全局开启某 Skill（写 global_skill_settings，覆盖 skills.json 默认值）"""
    await skill_settings.set_global(db, skill_id, True)
    logger.info("global skill=%s → enabled", skill_id)
    return {"ok": True, "skill_id": skill_id, "enabled": True}


@router.post("/api/skills/{skill_id}/disable")
async def global_disable_skill(skill_id: str):
    """全局关闭某 Skill"""
    await skill_settings.set_global(db, skill_id, False)
    logger.info("global skill=%s → disabled", skill_id)
    return {"ok": True, "skill_id": skill_id, "enabled": False}


@router.delete("/api/skills/{skill_id}/override")
async def reset_global_skill(skill_id: str):
    """删除全局覆盖，恢复 skills.json 默认值"""
    await skill_settings.reset_global(db, skill_id)
    return {"ok": True, "skill_id": skill_id, "reset": True}


# ── Marketplace API ──────────────────────────────────────────────────────────

_MARKETPLACE_DIR = Path(__file__).parent.parent / "skills" / "marketplace"
_USE_SKILLS_DIR  = Path(__file__).parent.parent / "skills" / "use_skills"


_SKIP_DIR_PREFIXES = ("download_", ".")  # 过滤临时下载目录和隐藏目录


def _iter_marketplace_skills(base_dir: Path):
    """递归扫描 marketplace 目录，返回所有包含 SKILL.md 的目录。
    自动跳过 download_* 等临时目录。
    """
    for skill_md in sorted(base_dir.rglob("SKILL.md")):
        # 跳过路径中含临时目录的 Skill
        parts = skill_md.relative_to(base_dir).parts
        if any(p.startswith(_SKIP_DIR_PREFIXES) for p in parts):
            continue
        yield skill_md.parent


def _find_marketplace_skill(dir_name: str) -> Path | None:
    """在 marketplace 目录中递归查找指定 dir_name 的 Skill 目录。"""
    for skill_dir in _iter_marketplace_skills(_MARKETPLACE_DIR):
        if skill_dir.name == dir_name:
            return skill_dir
    return None


def _get_skill_category(skill_dir: Path, base_dir: Path) -> str:
    """从目录结构推导 Skill 分类。
    规则：
    - {base}/cb_teams_marketplace/plugins/{plugin}/skills/{skill} → 分类 = plugin
    - {base}/{category}/{skill} → 分类 = category
    - {base}/{skill} → 分类 = "通用"
    """
    try:
        parts = skill_dir.relative_to(base_dir).parts
        if len(parts) >= 4 and "plugins" in parts:
            idx = list(parts).index("plugins")
            if idx + 1 < len(parts):
                return parts[idx + 1]
        if len(parts) >= 2:
            return parts[0]
    except ValueError:
        pass
    return "通用"


def _parse_skill_meta(skill_md: Path) -> dict:
    """从 SKILL.md frontmatter 提取 name / description / category。"""
    try:
        text = skill_md.read_text(encoding="utf-8")
        m = _re.match(r"^---\s*\n(.*?)\n---\s*\n", text, _re.DOTALL)
        if m:
            import yaml as _yaml
            fm = _yaml.safe_load(m.group(1)) or {}
            return {
                "name": fm.get("name") or skill_md.parent.name,
                "description": (fm.get("description") or "")[:300],
                "category": fm.get("category", ""),
            }
    except Exception:
        pass
    return {"name": skill_md.parent.name, "description": "", "category": ""}


@router.get("/api/skills/marketplace")
async def list_marketplace_skills():
    """列出 marketplace/ 目录下所有可用 Skill，并标记哪些已安装到 use_skills/。"""
    if not _MARKETPLACE_DIR.exists():
        return {"skills": []}

    installed = {p.name for p in _USE_SKILLS_DIR.iterdir() if p.is_dir()} \
        if _USE_SKILLS_DIR.exists() else set()

    skills = []
    for skill_dir in _iter_marketplace_skills(_MARKETPLACE_DIR):
        skill_md = skill_dir / "SKILL.md"
        meta = _parse_skill_meta(skill_md)
        # 优先用目录结构推导分类，frontmatter category 作补充
        category = _get_skill_category(skill_dir, _MARKETPLACE_DIR)
        if not category or category == "通用":
            category = meta.get("category") or "通用"
        skills.append({
            "dir_name": skill_dir.name,
            "name": meta["name"],
            "description": meta["description"],
            "category": category,
            "installed": skill_dir.name in installed,
        })
    return {"skills": skills}


@router.post("/api/skills/marketplace/{dir_name}/install")
async def install_marketplace_skill(dir_name: str):
    """将 marketplace/{dir_name} 复制到 use_skills/，并热重载 SkillLoader。"""
    # 安全：只允许字母数字、连字符、下划线
    if not re.match(r'^[\w\-]+$', dir_name):
        raise HTTPException(400, "非法目录名")

    src = _find_marketplace_skill(dir_name)
    if not src:
        raise HTTPException(404, f"marketplace 中不存在 Skill: {dir_name}")

    _USE_SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    dst = _USE_SKILLS_DIR / dir_name
    if dst.exists():
        return {"ok": True, "dir_name": dir_name, "already_installed": True}

    shutil.copytree(str(src), str(dst))

    # 热重载
    skill_catalog().reload()
    logger.info("marketplace skill installed: %s", dir_name)
    return {"ok": True, "dir_name": dir_name, "installed": True}


@router.delete("/api/skills/use/{dir_name}")
async def uninstall_use_skill(dir_name: str):
    """从 use_skills/ 删除已安装的 Skill，并热重载。"""
    if not re.match(r'^[\w\-]+$', dir_name):
        raise HTTPException(400, "非法目录名")

    dst = _USE_SKILLS_DIR / dir_name
    if not dst.exists():
        raise HTTPException(404, f"use_skills 中不存在: {dir_name}")

    shutil.rmtree(str(dst))

    skill_catalog().reload()
    logger.info("use_skill uninstalled: %s", dir_name)
    return {"ok": True, "dir_name": dir_name, "uninstalled": True}


# ── 项目 .Agent/skills 目录助手 ─────────────────────────────────────────────

async def _get_project_agent_skills_dir(project_id: str) -> Path:
    """返回项目 Skills 目录路径。
    P2: 优先 .ads/skills/，降级 .Agent/skills/（向后兼容）。
    """
    row = await project_repo.find_repo_location(db, project_id)
    if row and row.get("git_repo_path"):
        base = Path(row["git_repo_path"])
        ads_skills = base / ".ads" / "skills"
        if ads_skills.exists():
            return ads_skills
        return base / ".Agent" / "skills"
    fallback = Path(__file__).parent.parent / "data" / "project_skills" / project_id / ".Agent" / "skills"
    return fallback


@router.get("/api/projects/{project_id}/skills/marketplace")
async def list_project_marketplace_skills(project_id: str):
    """列出 marketplace/ 的所有 Skill，标记哪些已安装到该项目的 .Agent/skills/。"""
    if not _MARKETPLACE_DIR.exists():
        return {"skills": []}

    agent_skills_dir = await _get_project_agent_skills_dir(project_id)
    installed = {p.name for p in agent_skills_dir.iterdir() if p.is_dir()} \
        if agent_skills_dir.exists() else set()

    skills = []
    for skill_dir in _iter_marketplace_skills(_MARKETPLACE_DIR):
        skill_md = skill_dir / "SKILL.md"
        meta = _parse_skill_meta(skill_md)
        category = _get_skill_category(skill_dir, _MARKETPLACE_DIR)
        if not category or category == "通用":
            category = meta.get("category") or "通用"
        skills.append({
            "dir_name": skill_dir.name,
            "name": meta["name"],
            "description": meta["description"],
            "category": category,
            "installed": skill_dir.name in installed,
        })
    return {"skills": skills, "project_id": project_id}


@router.post("/api/projects/{project_id}/skills/marketplace/{dir_name}/install")
async def install_project_skill(project_id: str, dir_name: str):
    """将 marketplace/{dir_name} 复制到项目 .Agent/skills/。"""
    if not re.match(r'^[\w\-]+$', dir_name):
        raise HTTPException(400, "非法目录名")

    src = _find_marketplace_skill(dir_name)
    if not src:
        raise HTTPException(404, f"marketplace 中不存在 Skill: {dir_name}")

    agent_skills_dir = await _get_project_agent_skills_dir(project_id)
    agent_skills_dir.mkdir(parents=True, exist_ok=True)
    dst = agent_skills_dir / dir_name
    if dst.exists():
        return {"ok": True, "dir_name": dir_name, "already_installed": True}

    shutil.copytree(str(src), str(dst))
    logger.info("project=%s skill installed: %s → %s", project_id, dir_name, dst)
    return {"ok": True, "dir_name": dir_name, "installed": True, "path": str(dst)}


@router.delete("/api/projects/{project_id}/skills/use/{dir_name}")
async def uninstall_project_skill(project_id: str, dir_name: str):
    """从项目 .Agent/skills/ 删除已安装的 Skill。"""
    if not re.match(r'^[\w\-]+$', dir_name):
        raise HTTPException(400, "非法目录名")

    agent_skills_dir = await _get_project_agent_skills_dir(project_id)
    dst = agent_skills_dir / dir_name
    if not dst.exists():
        raise HTTPException(404, f"项目 Skills 中不存在: {dir_name}")

    shutil.rmtree(str(dst))
    logger.info("project=%s skill uninstalled: %s", project_id, dir_name)
    return {"ok": True, "dir_name": dir_name, "uninstalled": True}


# ── 项目级 Skill 管理 ────────────────────────────────────────────────────────

@router.get("/api/projects/{project_id}/skills")
async def list_project_skills(project_id: str):
    return skill_setting_views.project_view(
        project_id, skill_catalog().get_all_skills_status(), await skill_settings.project_rows(db, project_id),
        await skill_settings.global_overrides(db))


@router.post("/api/projects/{project_id}/skills/{skill_id}/enable")
async def enable_project_skill(project_id: str, skill_id: str):
    """为该项目启用某个 Skill（覆盖全局默认）"""
    await _upsert_skill_enabled(project_id, skill_id, True)
    logger.info("project=%s skill=%s → enabled", project_id, skill_id)
    return {"ok": True, "project_id": project_id, "skill_id": skill_id, "enabled": True}


@router.post("/api/projects/{project_id}/skills/{skill_id}/disable")
async def disable_project_skill(project_id: str, skill_id: str):
    """为该项目禁用某个 Skill"""
    await _upsert_skill_enabled(project_id, skill_id, False)
    logger.info("project=%s skill=%s → disabled", project_id, skill_id)
    return {"ok": True, "project_id": project_id, "skill_id": skill_id, "enabled": False}


@router.delete("/api/projects/{project_id}/skills/{skill_id}")
async def reset_project_skill(project_id: str, skill_id: str):
    """删除项目对该 Skill 的覆盖配置，恢复为全局默认"""
    await skill_settings.remove(db, project_id, skill_id, "global")
    return {"ok": True, "project_id": project_id, "skill_id": skill_id, "reset": True}


# ── 自定义 Skill 上传 / 删除 ─────────────────────────────────────────────────

@router.post("/api/projects/{project_id}/skills/upload")
async def upload_custom_skill(project_id: str, file: UploadFile = File(...)):
    """
    上传自定义 Skill .md 文件，自动注册到 project_skills 表。
    skill_id 由文件名（去掉 .md 后缀）生成，与全局 Skill ID 空间独立（加 `custom.` 前缀）。
    """
    if not (file.filename or "").lower().endswith(".md"):
        raise HTTPException(400, "只支持 .md 文件")

    raw_content = await file.read()
    try:
        content = raw_content.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(400, "文件编码必须是 UTF-8")

    if not content.strip():
        raise HTTPException(400, "文件内容不能为空")

    return await custom_skills.register(db, _CUSTOM_SKILLS_DIR, project_id, file.filename, content)


@router.delete("/api/projects/{project_id}/skills/custom/{skill_id:path}")
async def delete_custom_skill(project_id: str, skill_id: str):
    """删除项目自定义 Skill（文件 + 数据库记录）"""
    row = await skill_settings.custom_path(db, project_id, skill_id)
    if not row:
        raise HTTPException(404, f"自定义 Skill `{skill_id}` 不存在")

    # 删文件
    if row["custom_path"]:
        skill_file = _CUSTOM_SKILLS_DIR / row["custom_path"]
        if skill_file.exists():
            skill_file.unlink()

    # 删数据库记录
    await skill_settings.remove(db, project_id, skill_id, "custom")
    logger.info("自定义 Skill 删除: project=%s skill_id=%s", project_id, skill_id)
    return {"ok": True, "skill_id": skill_id, "project_id": project_id}


# ── helper ───────────────────────────────────────────────────────────────────



async def _upsert_skill_enabled(project_id: str, skill_id: str, enabled: bool) -> None:
    await skill_settings.set_project(db, project_id, skill_id, enabled)
