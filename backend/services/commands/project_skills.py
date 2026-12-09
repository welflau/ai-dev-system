"""项目内斜杠命令的技能清单和按名匹配。"""
import re as _re
from typing import Any, Optional


async def _list_project_skills_as_commands(project_id: str) -> list[dict[str, Any]]:
    """把项目本地 Skill 暴露成「伪命令」，供斜杠补全与触发。source=skill。"""
    from repositories.project_skill_sources import _enum_project_skill_dirs, _load_agent_skill
    out: list[dict[str, Any]] = []
    seen: set = set()
    for skill_dir_base in await _enum_project_skill_dirs(project_id):
        for skill_dir in sorted(skill_dir_base.iterdir()):
            if not (skill_dir.is_dir() and (skill_dir / "SKILL.md").exists()):
                continue
            if skill_dir.name in seen:
                continue
            seen.add(skill_dir.name)
            desc = skill_dir.name
            try:
                _content, _name = await _load_agent_skill(
                    f"agent.{skill_dir.name}", project_id
                )
                # 从 frontmatter 提取 description
                m = _re.match(r"^---\s*\n(.*?)\n---", (_content or ""), _re.DOTALL)
                if m:
                    import yaml as _yaml
                    fm = _yaml.safe_load(m.group(1)) or {}
                    desc = fm.get("description") or _name or skill_dir.name
            except Exception:
                pass
            out.append({
                "name": skill_dir.name,
                "description": (desc or "")[:200],
                "args_hint": "[任务描述]",
                "requires_project": True,
                "source": "skill",
            })
    return out


async def _match_project_skill(name: str, project_id: str) -> Optional[str]:
    """按命令名匹配项目本地 Skill，命中返回其 skill_id（agent.<name>），否则 None。"""
    from repositories.project_skill_sources import _enum_project_skill_dirs
    for skill_dir_base in await _enum_project_skill_dirs(project_id):
        candidate = skill_dir_base / name / "SKILL.md"
        if candidate.exists():
            return f"agent.{name}"
    return None
