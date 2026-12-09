"""收集实际生效的规则来源；优先展示项目里的套件副本。"""
import logging
from pathlib import Path

import plugin_scanner
from services.extension_inventory import CLIENTS, group_views, markdown_fields

logger = logging.getLogger(__name__)
BUILTIN_DIR = Path(__file__).resolve().parents[1] / "skills" / "rules"


def _read(path, source, *, stem=None, pack_name=None, **labels):
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return []
    fm, body = markdown_fields(text)
    fallback = (stem or path.stem).replace("-", " ").replace("_", " ").title()
    return [{"name": fm.get("name") or fm.get("title") or fallback, "description": fm.get("description", ""),
             "globs": fm.get("globs", ""), "preview": body[:150], "content": text,
             "source": source, "file": str(path), "pack_name": pack_name, **labels}]


def _rules(folder, source, **labels):
    patterns = ("*.md",) if source == "builtin" else ("*.md", "*.mdc")
    paths = sorted(p for glob in patterns for p in folder.rglob(glob))
    return [row for path in paths for row in _read(path, source, **labels)]


def _project(root):
    if not root:
        return []
    rows = [row for cli in CLIENTS for row in _rules(root / f".{cli}" / "rules", "project", cli=cli)]
    for cli in ("claude", "codebuddy", "workbuddy"):
        name = cli.upper() + ".md"
        for row in _read(root / f".{cli}" / name, "project", cli=cli):
            rows.append({**row, "name": name, "description": "项目主记忆文件（Pack rules 追加于此）",
                         "preview": row["content"][:150], "globs": ""})
    return rows


def _pack(root, packs_dir, name):
    rows, local = [], False
    if root:
        for cli in CLIENTS:
            folder = root / f".{cli}" / "packs" / name
            if (folder / "rules").exists():
                local = True  # 已安装的空目录也是项目副本。
                rows.extend(_rules(folder / "rules", "pack", pack_name=name, cli=cli))
            single = _read(folder / "rules.md", "pack", stem=name + "-rules", pack_name=name, cli=cli)
            rows.extend(single)
            local = local or bool(single)
    if not local:
        for scope in ("shared", "claude", "codebuddy"):
            folder = packs_dir / name / scope
            rows.extend(_read(folder / "rules.md", "pack", stem=name + "-rules", pack_name=name, scope=scope))
            rows.extend(_rules(folder / "rules", "pack", pack_name=name, scope=scope))
    return rows


def inventory(repo, installed, packs_dir):
    root = Path(repo) if repo else None
    plugins = []
    try:
        for plugin in plugin_scanner.iter_active_plugins():
            plugins.extend(_rules(Path(plugin["path"]) / "rules", "plugin", cli=plugin["cli"],
                                  plugin_name=plugin["name"], marketplace=plugin["marketplace"]))
    except Exception as exc:
        logger.debug("读取插件规则失败: %s", exc)
    return group_views({"builtin": _rules(BUILTIN_DIR, "builtin"), "project": _project(root),
                        "pack": [r for name in installed for r in _pack(root, packs_dir, name)], "plugin": plugins})
