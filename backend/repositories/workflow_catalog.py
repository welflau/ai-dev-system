"""读取项目、插件与宿主的工作流清单。项目优先；执行工具的装配不属于这里。"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, List, Optional

from workflow_contracts import WorkflowSkill, parse_workflow_skill

logger = logging.getLogger("skills.executable_loader")
_BUILTIN_ROOT = Path(__file__).resolve().parents[1] / "skills" / "executable_skills"


def _project_pack_skill_roots(repo_path: str) -> List[Path]:
    """项目级 skill 的 `skills/` 父目录们，按 IDE 目录约定展开。

    ADS 支持四种 IDE 的 pack 目录（见 api/projects.py:3066 的同款遍历）。
    `_find_skill_dir` 历史上只查了 `.claude`，装在 `.codebuddy/packs/` 下的
    skill 根本发现不了 —— 而 ADS 自己的 ConfigPack 装的正是 `.codebuddy`
    （plugin_scanner.py:13）。这里统一成四种都扫。
    """
    roots: List[Path] = []
    if not repo_path:
        return roots
    for cli in ("cursor", "claude", "codebuddy", "workbuddy"):
        packs = Path(repo_path) / f".{cli}" / "packs"
        if not packs.is_dir():
            continue
        try:
            for pack in sorted(packs.iterdir()):
                skills_dir = pack / "skills"
                if skills_dir.is_dir():
                    roots.append(skills_dir)
        except OSError as e:
            logger.warning("扫描 pack 目录失败 %s: %s", packs, e)
    return roots


def _plugin_skill_dirs() -> List[Path]:
    """插件 skill 目录。失败时降级为空列表，不让发现机制整体挂掉。"""
    try:
        from plugins.registry import iter_plugin_skill_dirs
        return list(iter_plugin_skill_dirs())
    except Exception as e:
        logger.warning("扫描插件 skill 失败: %s", e)
        return []


def _find_skill_dir(skill_id: str, repo_path: str = "") -> Optional[Path]:
    """按来源优先级定位 <id>/SKILL.md 所在目录。项目级 > 插件 > backend 内置。"""
    for skills_dir in _project_pack_skill_roots(repo_path):
        d = skills_dir / skill_id
        if (d / "SKILL.md").is_file():
            return d
    for d in _plugin_skill_dirs():
        if d.name == skill_id and (d / "SKILL.md").is_file():
            return d
    builtin = _BUILTIN_ROOT / skill_id
    if (builtin / "SKILL.md").is_file():
        return builtin
    return None


def _iter_skill_dirs(repo_path: str = "") -> List[Path]:
    """所有候选 skill 目录，**项目级在前**（同 stage_id 时覆盖插件 / 内置）。"""
    dirs: List[Path] = []
    for skills_dir in _project_pack_skill_roots(repo_path):
        try:
            dirs.extend(d for d in sorted(skills_dir.iterdir()) if d.is_dir())
        except OSError as e:
            logger.warning("扫描 skill 目录失败 %s: %s", skills_dir, e)
    dirs.extend(_plugin_skill_dirs())
    if _BUILTIN_ROOT.is_dir():
        try:
            dirs.extend(d for d in sorted(_BUILTIN_ROOT.iterdir()) if d.is_dir())
        except OSError as e:
            logger.warning("扫描内置 skill 目录失败: %s", e)
    return dirs


def discover_workflow_skills(repo_path: str = "") -> List[WorkflowSkill]:
    """扫出所有带 x-workflow 的 skill，供 compose_workflow_stages 建图。

    扫描范围（与 _find_skill_dir 同一套优先级）：
      <repo>/.{cursor,claude,codebuddy,workbuddy}/packs/*/skills/*/SKILL.md
      backend/plugins/*/skills/*/SKILL.md
      backend/skills/executable_skills/*/SKILL.md

    **kind lint 在这里执行**（三道闸的第 1 道）：consumes/produces 引用未注册
    的 kind、produces 了 inline/builtin kind、自环 —— 任一命中则该 skill 出局
    并打 ERROR。不拦的后果是下游 consumes 永远匹配不上，流水线静默少跑一步。

    stage_id 去重：**先到先得**，项目级先扫所以能覆盖内置同名 skill。
    """
    from artifacts.kinds import lint_kind_refs

    from skills.frontmatter import _parse_frontmatter

    found: Dict[str, WorkflowSkill] = {}       # stage_id → skill
    for skill_dir in _iter_skill_dirs(repo_path):
        md_path = skill_dir / "SKILL.md"
        if not md_path.is_file():
            continue
        try:
            text = md_path.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            logger.warning("读 %s 失败: %s", md_path, e)
            continue

        fm, _body = _parse_frontmatter(text)
        if not isinstance(fm, dict):
            continue

        wf = parse_workflow_skill(skill_dir.name, fm, source_path=md_path)
        if wf is None:
            continue

        if wf.stage_id in found:
            logger.info(
                "skill %s 的 stage_id='%s' 已被 %s 占用，跳过（项目级优先）",
                wf.skill_id, wf.stage_id, found[wf.stage_id].skill_id,
            )
            continue

        lint = lint_kind_refs(wf.skill_id, wf.consume_kinds, wf.produce_kinds)
        if not lint.ok:
            for err in lint.errors:
                logger.error("❌ %s（%s）", err, md_path)
            logger.error("❌ skill %s 因 kind 校验失败出局", wf.skill_id)
            continue
        for warn in lint.warnings:
            logger.warning("⚠️ %s", warn)

        found[wf.stage_id] = wf

    if found:
        logger.info("🔍 发现 %d 个 workflow skill: %s",
                    len(found), sorted(found))
    return list(found.values())
