"""项目 Agent 清单。同名定义只启用一个，顺序为用户、套件、插件、内置。"""
import logging
from pathlib import Path

from services.extension_inventory import active_plugins, markdown_fields

logger = logging.getLogger(__name__)
_ROLES = {"ProductAgent": ("📝", "产品经理 — 需求拆单 + 产品验收"), "ArchitectAgent": ("🏗️", "架构师 — 增量架构设计"),
          "DevAgent": ("💻", "开发工程师 — 代码开发 + 自测"), "TestAgent": ("🧪", "测试工程师 — 5层质量测试"),
          "ReviewAgent": ("🔍", "代码审查 — 读取实际代码审查"), "DeployAgent": ("🚀", "运维工程师 — 三环境部署"),
          "ChatAssistant": ("💬", "AI 助手 — 聊天 + 工具调用")}


def builtins(agents):
    rows = []
    for name, agent in agents.items():
        icon, role = _ROLES.get(name, ("🤖", name))
        try:
            rows.append({"name": name, "description": role, "emoji": icon, "source": "builtin", "pack_name": None,
                         "react_mode": getattr(getattr(agent, "react_mode", None), "value", "single"),
                         "actions": agent.list_actions()})
        except Exception as exc:
            logger.debug("读取已注册 Agent %s 失败: %s", name, exc)
    return rows


def _entries(directory):
    for path in sorted(directory.glob("*.md")):
        try:
            text = path.read_text(encoding="utf8")
        except (OSError, UnicodeError):
            continue
        fields, body = markdown_fields(text)
        yield {"name": fields.get("name") or path.stem, "file": path.name, "path": path.as_posix(),
               "description": fields.get("description", ""), "model": fields.get("model", ""),
               "color": fields.get("color", ""), "emoji": fields.get("emoji", ""), "preview": body[:200], "content": text}


def inventory(builtin, repo, installed, packs_dir):
    groups = {"builtin": builtin, "pack": [], "plugin": [], "user": []}
    if repo:
        # Path 沿用所在文件系统的大小写规则；多个套件同时提供时保留首个来源。
        by_filename = {}
        for pack in installed:
            for scope in ("shared", "claude", "codebuddy"):
                for path in (packs_dir / pack / scope / "agents").glob("*.md"):
                    by_filename.setdefault(Path(path.name), pack)
        for cli in ("claude", "codebuddy"):
            for row in _entries(Path(repo) / f".{cli}" / "agents"):
                pack = by_filename.get(Path(row["file"]))
                source = "pack" if pack else "user"
                groups[source].append({**row, "cli": cli, "source": source, "pack_name": pack})
    for plugin in active_plugins():
        for row in _entries(Path(plugin["path"]) / "agents"):
            groups["plugin"].append({**row, "source": "plugin", "pack_name": None, "plugin_name": plugin["name"],
                                     "marketplace": plugin["marketplace"], "cli": plugin["cli"]})
    winners = {}
    for source in ("user", "pack", "plugin", "builtin"):
        for row in groups[source]:
            winner = winners.setdefault(row["name"], row)
            row.update(is_active=row is winner, override_by=None if row is winner else winner["source"])
    all_rows = [row for entries in groups.values() for row in entries]
    return {**groups, "all": all_rows, "counts": {**{k: len(v) for k, v in groups.items()}, "total": len(all_rows)}}
