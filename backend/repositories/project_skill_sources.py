"""项目和额外工作区里的本地技能，只负责枚举、读取及展示元数据。"""
import database
from pathlib import Path
import json as _json
import re as _re
import logging
from typing import Dict, Any
from repositories import projects as project_repo

logger = logging.getLogger(__name__)


async def _enum_project_skill_dirs(project_id: str) -> list:
    """枚举项目所有 Skill「读取」目录（存在才返回，按优先级去重）。

    覆盖多套 CLI 约定：.ads/skills、.Agent/skills、.codebuddy/skills、.workbuddy/skills、
    .cursor/skills、.claude/skills。
    这样 .codebuddy/.workbuddy/.cursor/skills/ 里的 Skill（如 ue-py-run）也能被 agent.* 索引与加载。
    同时并入 extra_paths 里的项目路径。
    """

    dirs: list = []
    repo_paths: list = []
    try:
        row = await project_repo.workspace_paths(database.db, project_id)
        if row:
            if row.get("git_repo_path"):
                repo_paths.append(row["git_repo_path"])
            try:
                extra = _json.loads(row.get("extra_paths") or "[]")
                repo_paths += [
                    p["path"] for p in extra
                    if isinstance(p, dict) and p.get("path")
                ]
            except (TypeError, ValueError, AttributeError):
                pass
    except Exception:
        pass

    for rp in repo_paths:
        base = Path(rp)
        for sub in (".ads/skills", ".Agent/skills", ".codebuddy/skills", ".workbuddy/skills",
                    ".cursor/skills", ".cursor/skills-cursor", ".claude/skills"):
            d = base / sub
            if d.exists() and d not in dirs:
                dirs.append(d)

    # 兜底：无仓库路径时的 data 目录
    if not repo_paths:
        fallback = (Path(__file__).resolve().parents[1] / "data"
                    / "project_skills" / project_id / ".Agent" / "skills")
        if fallback.exists():
            dirs.append(fallback)
    return dirs


async def _read_agent_skill(skill_id: str, project_id: str):
    """读取项目本地 Skill 的正文 + frontmatter。返回 (content, fm dict)。

    在所有项目 Skill 目录（.ads / .Agent / .codebuddy / .workbuddy / .cursor / .claude）
    中按 dir_name 查找，第一个命中即用（目录顺序即优先级）。
    找不到或读失败时返回 (None, {})。
    """
    dir_name = skill_id.removeprefix("agent.")
    if not dir_name or dir_name in {".", ".."} or any(c in dir_name for c in "/\\\\:"):
        return None, {}
    skill_md = None
    for agent_dir in await _enum_project_skill_dirs(project_id):
        candidate = agent_dir / dir_name / "SKILL.md"
        if candidate.resolve().is_relative_to(agent_dir.resolve()) and candidate.is_file():
            skill_md = candidate
            break
    if skill_md is None:
        return None, {}
    try:
        content = skill_md.read_text(encoding="utf-8").strip()
    except Exception as e:
        logger.warning("read agent skill %s failed: %s", skill_id, e)
        return None, {}

    m = _re.match(r"^---\s*\n(.*?)\n---\s*\n", content, _re.DOTALL)
    fm: Dict[str, Any] = {}
    if m:
        try:
            import yaml as _yaml
            fm = _yaml.safe_load(m.group(1)) or {}
            if not isinstance(fm, dict):
                fm = {}
        except Exception:
            fm = {}
    return content, fm


def _fm_truthy(fm: Dict[str, Any], key: str) -> bool:
    """frontmatter 布尔字段 —— YAML 可能解析成 bool，也可能是 "true" 字符串。"""
    v = fm.get(key)
    if isinstance(v, bool):
        return v
    return str(v).strip().strip("\"'").lower() in ("true", "yes", "1")


async def _agent_skill_meta(skill_id: str, project_id: str) -> Dict[str, Any]:
    """取项目本地 Skill 的索引用元信息。

    disable-model-invocation 的语义是「禁止模型自动触发，只能用户显式点名时用」。
    索引里必须把它和普通 Skill 区分开，否则模型会当成随便可加载的一条。
    """
    _, fm = await _read_agent_skill(skill_id, project_id)
    dir_name = skill_id.removeprefix("agent.")
    return {
        "name": fm.get("name") or dir_name,
        "description": (str(fm.get("description") or "").strip() or "项目本地 Skill"),
        "manual_only": _fm_truthy(fm, "disable-model-invocation"),
    }


async def _load_agent_skill(skill_id: str, project_id: str):
    """加载项目本地 Skill 的 SKILL.md 内容。返回 (content, name)。"""
    content, fm = await _read_agent_skill(skill_id, project_id)
    if content is None:
        return None, skill_id
    return content, fm.get("name") or skill_id.removeprefix("agent.")
