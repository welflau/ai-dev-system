"""只读钩子清单；展示命令原文，不展开变量或执行命令。"""
import json
import logging
from pathlib import Path

import plugin_scanner
from services.extension_inventory import CLIENTS, group_views, workspace_roots

logger = logging.getLogger(__name__)


def _read(path, base, source, *, pack_name=None, **labels):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    hooks = data.get("hooks", data if source in ("pack", "plugin") else {})
    if not isinstance(hooks, dict):
        return []
    rows = []
    for event, bindings in hooks.items():
        if not isinstance(bindings, list):
            continue
        for binding in bindings:
            if not isinstance(binding, dict) or not isinstance(binding.get("hooks"), list):
                continue
            matcher = binding.get("matcher") or binding.get("tool_name") or ""
            for hook in binding["hooks"]:
                if not isinstance(hook, dict) or not isinstance(cmd := hook.get("command", ""), str):
                    continue
                rows.append({"name": f"{event} [{matcher}]" if matcher else event, "event": event,
                             "matcher": matcher, "command": cmd, "hook_type": hook.get("type", "command"),
                             "timeout": hook.get("timeout"), "description": cmd[:120], "source": source,
                             "pack_name": pack_name, "file": str(path), "rel_path": path.relative_to(base).as_posix(),
                             "content": json.dumps(hook, ensure_ascii=False), "preview": cmd[:150], **labels})
    return rows


def _settings(roots, source):
    return [row for root in roots for cli in CLIENTS
            for row in _read(root / f".{cli}" / "settings.json", root, source, cli=cli)]


def inventory(workspace, installed, packs_dir):
    pack_rows = []
    for name in installed:
        base = packs_dir / name
        for sub in ("shared", "claude", "codebuddy"):
            for path in sorted((base / sub / "hooks").glob("*.json")):
                pack_rows.extend(_read(path, base, "pack", pack_name=name))
    plugins = []
    try:
        for pl in plugin_scanner.iter_active_plugins():
            base = Path(pl["path"])
            for path in sorted((base / "hooks").glob("*.json")):
                plugins.extend(_read(path, base, "plugin", cli=pl["cli"], plugin_name=pl["name"],
                                     marketplace=pl["marketplace"], plugin_root=pl["path"]))
    except Exception as exc:
        logger.debug("读取插件钩子失败: %s", exc)
    return group_views({"builtin": _settings([Path.home()], "builtin"), "project": _settings(workspace_roots(workspace), "project"),
                        "pack": pack_rows, "plugin": plugins})
