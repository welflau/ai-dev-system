"""只读的斜杠命令定义；展示和补全按同一来源优先级合并。"""
import logging
from pathlib import Path
from typing import Any, Dict

logger = logging.getLogger(__name__)
SYSTEM_DIR = Path(__file__).resolve().parents[2] / "skills" / "commands"
PROJECT_CLIENTS = ("claude", "codebuddy", "workbuddy", "cursor", "ads")

_BUILTIN_COMMANDS: Dict[str, Dict[str, Any]] = {
    "compact": {
        "description": "手动触发对话历史压缩，减少 context 占用",
        "args_hint": "",
        "requires_project": False,
    },
    "memory": {
        "description": "查看或搜索 Agent 记忆",
        "args_hint": "[query]",
        "requires_project": False,
    },
    "think": {
        "description": "切换 Extended Thinking 模式（on/off/adaptive）",
        "args_hint": "<on|off|adaptive>",
        "requires_project": False,
    },
    "skills": {
        "description": "查看当前项目已加载的 Skills 和 Rules",
        "args_hint": "",
        "requires_project": False,
    },
    "doctor": {
        "description": "检查 ADS 运行环境健康状态（DB / LLM / MCP / Git）",
        "args_hint": "",
        "requires_project": False,
    },
    "cost": {
        "description": "查看 LLM 使用费用（今日 / 本月 / 当前 session）",
        "args_hint": "[--today|--month|--session]",
        "requires_project": False,
    },
    "review": {
        "description": "对 git staged diff 做代码审查（/aicr-check 别名）",
        "args_hint": "",
        "requires_project": True,
    },
    "mcp": {
        "description": "查看或管理项目 MCP server（/mcp-config 别名）",
        "args_hint": "[enable|disable|add] [server名]",
        "requires_project": True,
    },
    "init": {
        "description": "初始化项目 .ads/ 目录（/ads-init 别名）",
        "args_hint": "[--claude] [--force]",
        "requires_project": True,
    },
    "diff": {
        "description": "查看当前项目 git diff",
        "args_hint": "[--staged] [文件路径]",
        "requires_project": True,
    },
    "config": {
        "description": "查看或修改当前 session 配置（model / think / compaction 等）",
        "args_hint": "[key] [value]",
        "requires_project": False,
    },
    "commit": {
        "description": "AI 辅助生成 commit message 并提交",
        "args_hint": "[消息]",
        "requires_project": True,
    },
    "context": {
        "description": "查看当前 session context token 使用分布",
        "args_hint": "",
        "requires_project": False,
    },
    "ue-run": {
        "description": "在运行中的 UE Editor 执行 Python 代码",
        "args_hint": "<python code>",
        "requires_project": True,
    },
    "ue-bp-gen": {
        "description": "生成 Blueprint 并写入 UE Editor",
        "args_hint": "<描述>",
        "requires_project": True,
    },
    "ue-level": {
        "description": "生成并布置 UE 关卡",
        "args_hint": "<描述>",
        "requires_project": True,
    },
    "help": {
        "description": "显示所有可用命令",
        "args_hint": "",
        "requires_project": False,
    },
    "model": {
        "description": "查看或切换当前模型",
        "args_hint": "[模型名]",
        "requires_project": False,
    },
    "clear": {
        "description": "清空当前对话历史",
        "args_hint": "",
        "requires_project": False,
    },
    "status": {
        "description": "查看 LLM 连接状态和系统信息",
        "args_hint": "",
        "requires_project": False,
    },
    "tasks": {
        "description": "查看正在执行的工单/任务（同时打开分屏任务面板）",
        "args_hint": "",
        "requires_project": False,
    },
    "todos": {
        "description": "/tasks 的别名",
        "args_hint": "",
        "requires_project": False,
    },
    "agents": {
        "description": "查看所有 Agent 及其状态",
        "args_hint": "",
        "requires_project": False,
    },
}


def _parse_command_md(content: str, name: str, source: str = "system") -> Dict[str, Any]:
    """解析命令 .md 文件的 frontmatter，返回命令元数据。"""
    description = ""
    args_hint = ""
    requires_project = False
    if content.startswith("---"):
        fm_end = content.find("---", 3)
        if fm_end > 0:
            fm = content[3:fm_end]
            for line in fm.splitlines():
                if line.startswith("description:"):
                    description = line.split(":", 1)[1].strip().strip('"\'')
                elif line.startswith("args_hint:"):
                    args_hint = line.split(":", 1)[1].strip().strip('"\'')
                elif line.startswith("requires_project:"):
                    requires_project = "true" in line.lower()
    return {
        "description": description or f"/{name} 命令",
        "args_hint": args_hint,
        "requires_project": requires_project,
        "from_disk": True,
        "source": source,
    }


def read_entry(path, name, source):
    try:
        content = path.read_text(encoding="utf8")
    except (OSError, UnicodeError) as exc:
        logger.debug("读取命令定义失败 %s: %s", path.name, exc)
        return None
    info = _parse_command_md(content, name, source)
    return {**info, "name": name, "file": str(path), "content": content, "preview": content[:150]}


def directory_entries(directory, source, *, recurse=True, openspec=False):
    paths = directory.rglob("*.md") if recurse else directory.glob("*.md")
    for path in sorted(paths):
        rel = path.relative_to(directory).with_suffix("")
        label = source
        if openspec and len(rel.parts) > 1:
            first = rel.parts[0].lower()
            if "openspec" in first or first == "opsx":
                label = "openspec"
        entry = read_entry(path, rel.as_posix(), label)
        if entry:
            yield entry


def _project_entries(repo_path):
    if repo_path:
        for cli in PROJECT_CLIENTS:
            yield from directory_entries(Path(repo_path) / f".{cli}" / "commands", cli, openspec=True)


def definitions(repo_path=""):
    entries = {name: {**info, "name": name, "file": "", "content": "", "preview": ""} for name, info in _BUILTIN_COMMANDS.items()}
    entries.update((r["name"], r) for r in directory_entries(SYSTEM_DIR, "system", recurse=False))
    entries.update((r["name"], r) for r in _project_entries(repo_path))
    return entries


def _metadata(entries):
    return {e["name"]: {k: v for k, v in e.items() if k not in ("file", "content", "preview", "name")}
            for e in entries}


def _load_disk_commands():
    return _metadata(directory_entries(SYSTEM_DIR, "system", recurse=False))


def _load_project_commands(repo_path):
    return _metadata(_project_entries(repo_path))


def get_all_commands(repo_path=""):
    return {**_BUILTIN_COMMANDS, **_load_disk_commands(), **_load_project_commands(repo_path)}
