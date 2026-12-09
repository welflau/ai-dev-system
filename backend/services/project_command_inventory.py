"""为项目面板列出实际命令文件及套件、插件来源。"""
from pathlib import Path

from services.commands.catalog import _BUILTIN_COMMANDS, definitions, directory_entries
from services.extension_inventory import active_plugins, CLIENTS, group_views


def _pack_origin(name, installed, packs_dir):
    return next((pack for pack in installed if any((packs_dir / pack / scope / "commands" / (name + ".md")).is_file()
                for scope in ("shared", "claude", "codebuddy"))), None)


def inventory(repo, installed, packs_dir):
    groups = {key: [] for key in ("builtin", "project", "user", "pack", "openspec", "plugin")}
    pack_from_disk = []
    for name, entry in definitions(repo).items():
        source = entry.get("source", "system")
        pack_name = None
        if source == "openspec":
            label = source
        elif source in (*CLIENTS, "ads"):
            label = "project"
        elif name in _BUILTIN_COMMANDS:
            label = "builtin"
        else:
            pack_name = _pack_origin(name, installed, packs_dir) if repo else None
            label = "pack" if pack_name else "user"
        row = {key: entry[key] for key in ("name", "description", "file", "content", "preview")}
        row.update(pack_name=pack_name, source=label, cli=source if source in CLIENTS else "")
        (pack_from_disk if label == "pack" else groups[label]).append(row)
    if repo:
        for pack in installed:
            for cli in ("claude", "codebuddy"):
                directory = Path(repo) / f".{cli}" / "packs" / pack / "commands"
                groups["pack"].extend({**row, "pack_name": pack, "cli": cli} for row in directory_entries(directory, "pack"))
    groups["pack"].extend(pack_from_disk)
    for plugin in active_plugins():
        groups["plugin"].extend({**row, "pack_name": None, "cli": plugin["cli"], "plugin_name": plugin["name"],
                                 "marketplace": plugin["marketplace"]}
                                for row in directory_entries(Path(plugin["path"]) / "commands", "plugin"))
    return group_views(groups)
