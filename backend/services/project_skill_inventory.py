"""项目技能清单的磁盘访问和显示规则。整个扫描在工作线程内执行。"""
import os
import logging
from pathlib import Path

import plugin_scanner
from services.extension_inventory import CLIENTS, workspace_roots, markdown_fields, group_views
from skill_compat import analyze_skill_compat

logger = logging.getLogger("api.projects")


def builtin_skills(loader):
    rows = []
    for sid, info in loader.get_all_skills_status().items():
        cfg = loader.skills.get(sid, {})
        path = cfg.get("file_path") if cfg.get("type") == "marketplace_item" else (
            str(loader.base_dir / cfg["prompt_file"]) if cfg.get("prompt_file") else "")
        content = ""
        try:
            if path and Path(path).is_file():
                content = Path(path).read_text(encoding="utf-8")
            if not content:
                content = loader.get_skill_prompt(sid) or ""
        except (ValueError, OSError) as exc:
            logger.debug("读取内置技能 %s: %s", sid, exc)
        rows.append({"id": sid, "name": info["name"], "description": info["description"], "source": "builtin",
                     "pack_name": None, "enabled": info["enabled"], "priority": info["priority"],
                     "file": path or "", "content": content[:4000], "preview": content[:150]})
    return rows


def display_fields(text, stem):
    fields, body = markdown_fields(text)
    return {"name": fields.get("name") or stem.replace("-", " ").replace("_", " ").title(),
            "description": fields.get("description", ""), "preview": body[:150]}


def list_dir(path):
    try:
        return sorted(path.iterdir())
    except OSError:
        return []


class SkillFiles:
    def __init__(self, packs_dir, installed):
        self.origins = {}
        for name in installed:
            for sub in ("shared", "claude", "codebuddy"):
                for path in list_dir(packs_dir / name / sub / "skills"):
                    if (path / "SKILL.md").is_file():
                        self.origins.setdefault(os.path.normcase(path.name), name)

    def read(self, path, stem, folder, source, base, cli):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return None
        origin = self.origins.get(os.path.normcase(stem))
        if origin:
            source = "pack"
        elif stem.lower().startswith("openspec") or "openspec" in str(folder).lower():
            source = "openspec"
        fields = display_fields(text, stem)
        return {**fields, "source": source, "pack_name": origin, "cli": cli, "id": fields["name"],
                "file": str(path), "path": path.as_posix(), "rel_path": path.relative_to(base).as_posix(),
                **analyze_skill_compat(text, cli), "content": text[:4000]}

    def directory(self, folder, source, base, cli):
        rows = []
        for entry in list_dir(folder):
            md = entry / "SKILL.md" if entry.is_dir() else entry
            if md.suffix == ".md" and md.is_file():
                row = self.read(md, entry.stem, folder, source, base, cli)
                if row:
                    rows.append(row)
        return rows

    def project_packs(self, root, cli):
        rows = []
        for pack in list_dir(root / f".{cli}" / "packs"):
            for row in self.directory(pack / "skills", "pack", root, cli):
                rows.append({**row, "pack_name": pack.name})
        return rows

    def plugin_rows(self):
        rows = []
        for plugin in plugin_scanner.iter_active_plugins():
            root, cli = Path(plugin["path"]), plugin["cli"]
            found = self.directory(root / "skills", "plugin", root, cli)
            md = root / "SKILL.md"
            if md.is_file() and (row := self.read(md, md.stem, root, "plugin", root, cli)):
                found.append(row)
            rows.extend({**r, "source": "plugin", "plugin_name": plugin["name"], "marketplace": plugin["marketplace"]}
                        for r in found)
        return rows


def _unique(rows):
    seen = set()
    for row in rows:
        if row["file"] not in seen:
            yield row
            seen.add(row["file"])


def inventory(workspace, installed, loader, packs_dir):
    roots, home = workspace_roots(workspace), Path.home()
    files = SkillFiles(packs_dir, installed)
    groups = {key: [] for key in ("builtin", "project", "user", "pack", "openspec", "plugin")}
    # 可选来源损坏不应遮蔽其余来源。
    try:
        groups["builtin"] = builtin_skills(loader)
    except Exception as exc:
        logger.debug("读取内置技能目录失败: %s", exc)
    for root in roots:
        for cli in CLIENTS:
            groups["pack"].extend(files.project_packs(root, cli))
    for source, paths in (("project", roots), ("user", [home])):
        for root in paths:
            for cli in CLIENTS:
                for row in files.directory(root / f".{cli}" / "skills", source, root, cli):
                    groups[row["source"]].append(row)
        if source == "user":
            for row in files.directory(home / ".cursor" / "skills-cursor", "user", home, "cursor"):
                groups[row["source"]].append(row)
    try:
        groups["plugin"] = files.plugin_rows()
    except Exception as exc:
        logger.debug("扫描插件技能失败: %s", exc)
    for key in ("project", "user", "pack", "openspec", "plugin"):
        groups[key] = list(_unique(groups[key]))
    return group_views(groups)
