"""把本地目录（含 SKILL.md）安装成 Skill 的公共实现（L2）。

被 actions/chat/install_local_skill.py（L3 动作）和 api/chat（L1 端点）共用，
这样 L1 不用反向依赖 L3。skill_loader 的重载经 runtime_facade（L0）做，
避免本模块直接依赖 skills（L3）。
"""
from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path
from typing import Any, Dict

import runtime_facade

logger = logging.getLogger("skill_install")

_USE_SKILLS_DIR = Path(__file__).resolve().parent / "skills" / "use_skills"
_CODEBUDDY_SKILLS_DIR = Path.home() / ".codebuddy" / "skills"
_SCOPES = ("system", "codebuddy")
_SAFE_NAME = re.compile(r"^[A-Za-z0-9._-]+$")
_SCOPE_LABEL = {"system": "ADS 系统 use_skills/", "codebuddy": "CodeBuddy ~/.codebuddy/skills/"}


def _target_dir(scope: str) -> Path:
    return _USE_SKILLS_DIR if scope == "system" else _CODEBUDDY_SKILLS_DIR


def _parse_meta(skill_md: Path) -> dict:
    try:
        import yaml as _yaml
        text = skill_md.read_text(encoding="utf-8")
        m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.DOTALL)
        if m:
            fm = _yaml.safe_load(m.group(1)) or {}
            return {"name": (fm.get("name") or "").strip(),
                    "description": (fm.get("description") or "").strip()[:200]}
    except Exception:
        pass
    return {"name": "", "description": ""}


async def install_local_skill_impl(
    source_path: str, scope: str = "system", name: str = "", overwrite: bool = False,
) -> Dict[str, Any]:
    """校验并安装本地 Skill。返回 {ok, error?, dir_name, scope, name, skill_content, ...}。"""
    source_text = (source_path or "").strip().strip('"\'')
    if not source_text:
        return {"ok": False, "error": "请提供 source_path（本地目录路径）"}
    scope = (scope or "system").strip().lower()
    if scope not in _SCOPES:
        scope = "system"
    name = (name or "").strip()

    src = Path(source_text).expanduser()
    if not src.is_dir():
        return {"ok": False, "error": f"目录不存在或不是文件夹: {src}"}
    skill_md = src / "SKILL.md"
    if not skill_md.is_file():
        return {"ok": False, "error": f"{src} 里没有 SKILL.md，看起来不是 Skill 包"}

    meta = _parse_meta(skill_md)
    target_name = name or src.name
    if not _SAFE_NAME.match(target_name):
        return {"ok": False, "error": f"非法名称: {target_name}（只允许字母数字 . _ -）"}

    dst_dir = _target_dir(scope)
    dst = dst_dir / target_name
    try:
        if src.resolve() == dst.resolve():
            return {"ok": False, "error": "源目录和目标目录相同"}
    except OSError:
        pass

    if dst.exists():
        if not overwrite:
            return {"ok": True, "dir_name": target_name, "scope": scope,
                    "name": meta["name"] or target_name, "skill_content": "", "already_installed": True,
                    "message": f"Skill「{meta['name'] or target_name}」已经装在 {_SCOPE_LABEL[scope]}；需要覆盖时传 overwrite=true"}
        shutil.rmtree(str(dst))

    dst_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(str(src), str(dst))

    if scope == "system":
        runtime_facade.skills_reload()

    skill_content = ""
    try:
        skill_content = (dst / "SKILL.md").read_text(encoding="utf-8").strip()[:4000]
    except (OSError, UnicodeError):
        pass

    logger.info("install_local_skill: %s → %s (%s)", src, dst, scope)
    return {"ok": True, "dir_name": target_name, "scope": scope,
            "name": meta["name"] or target_name, "skill_content": skill_content,
            "message": f"✅ 已把「{meta['name'] or target_name}」安装到 {_SCOPE_LABEL[scope]}，可立即按文档使用。"}
