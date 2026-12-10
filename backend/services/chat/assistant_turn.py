"""单轮助手回复的累积状态；项目聊天和全局聊天共用相同的事件与历史格式。"""
import re as _re
from dataclasses import dataclass, field


@dataclass
class AssistantTurn:
    project_chat: bool
    text: str = ""
    action: dict | None = None
    paths: list[str] = field(default_factory=list)
    rounds: list[dict] = field(default_factory=list)
    steps: list[dict] = field(default_factory=list)
    _pending_thinking: str = ""

    @property
    def current_round(self):
        return self.rounds[-1] if self.rounds else None

    def thinking_for_history(self, fallback=None):
        return self.rounds or fallback or self.steps or None

    def consume(self, ev: dict, labels: dict) -> dict | None:
        """记录一个非终止事件并返回公开字段。None 表示该事件不向当前会话发送。"""
        kind = ev.get("type")
        if kind == "context_memory" and self.project_chat:
            return {"count": ev["count"], "memories": ev["memories"]}
        if kind == "text_delta":
            self.text += ev["delta"]
            return {"delta": ev["delta"]}
        if kind == "action":
            self.action = ev.get("payload") or {k: v for k, v in ev.items() if k != "type"}
            return self.action
        if kind == "round_start":
            self.rounds.append({"round": ev["round"], "reasoning": "", "steps": [], "events": []})
            self._pending_thinking = ""
            return {"round": ev["round"]}
        if kind == "thinking_delta":
            delta = ev["delta"] or ""
            self._pending_thinking += delta
            if self.current_round is not None:
                self.current_round["reasoning"] += delta
            return {"delta": ev["delta"]}
        if kind == "thinking_done":
            if self.current_round is not None:
                if ev.get("text"):
                    self.current_round["reasoning"] = ev["text"]
                self._flush_thinking(ev.get("text") or self._pending_thinking)
            return {"text": ev.get("text", "")}
        if kind == "tool_start":
            name = ev["tool"]
            inputs = ev.get("input", {})
            if self.project_chat:
                inputs = inputs or {}
                self.paths.extend(_paths_from_tool_payload(name, inputs))
            data = {"tool": name, "label": labels.get(name, f"🔧 {name}"), "input": inputs}
            if ev.get("tool_use_id"):
                data["task_id"] = ev["tool_use_id"]
            return data
        if kind == "tool_done":
            step = {"tool": ev["tool"], "args_hint": ev.get("args_hint", ""),
                    "summary": ev.get("summary", ""), "duration_ms": ev.get("duration_ms", 0)}
            if ev.get("tool_use_id"):
                step["task_id"] = ev["tool_use_id"]
            if ev.get("success") is False:
                step["success"] = False
            if self.project_chat:
                self.paths.extend(_paths_from_tool_payload(ev["tool"], None, step["args_hint"]))
                step["result"] = ev.get("result", "")
            self.steps.append(step)
            if self.current_round is not None:
                self._flush_thinking(self._pending_thinking)
                self.current_round["steps"].append(step)
                self.current_round["events"].append({"type": "tool", **step})
            return step
        return None

    def _flush_thinking(self, text: str):
        if text.strip():
            self.current_round["events"].append({"type": "thinking", "text": text})
        self._pending_thinking = ""

    def files_suffix(self, repo_root: str) -> str:
        if not self.project_chat or "涉及文件（完整路径）" in self.text:
            return ""
        return _build_touched_files_block(self.paths, repo_root)


# 读写类工具：落库时需要保留完整相对路径
_FILE_TOUCH_TOOLS = {
    "Write", "Edit", "Read", "write_file", "edit_file", "create_file",
    "read_file", "read_files", "read_local_file", "git_read_file",
}


def _tool_short_name(tool: str) -> str:
    return tool.split("__")[-1] if "__" in (tool or "") else (tool or "")


# args_hint 里这些键是命令 / 查询 / 检索词等正文，不是路径；里面带 / 也不算涉及文件。
_NON_PATH_HINT = _re.compile(r"\(\s*(?:command|cmd|script|query|pattern|content|url)\s*:", _re.IGNORECASE)


def _is_non_path_hint(args_hint: str) -> bool:
    return bool(_NON_PATH_HINT.match((args_hint or "").strip()))


# 混进路径列表的 shell 命令：args_hint 原样（带括号）或含命令连接符
_COMMAND_LIKE = _re.compile(r"^\(|(?:^|\s)(?:&&|\|\||;|`)\s")
_TEMP_CHAT_IMAGE = _re.compile(r"(?:^|/)ads-chat-images-[^/]+/attachment-\d+\.(?:png|jpg|gif|webp)$")


def _looks_like_command(path: str) -> bool:
    return bool(_COMMAND_LIKE.search(path or ""))


def _paths_from_tool_payload(tool: str, tool_input: dict | None, args_hint: str = "") -> list[str]:
    """从工具入参 / args_hint 提取路径（尽量保留目录，不只文件名）。"""
    out: list[str] = []
    short = _tool_short_name(tool)
    inp = tool_input if isinstance(tool_input, dict) else {}

    for k in ("path", "file_path", "filePath", "file", "filename"):
        v = inp.get(k)
        if isinstance(v, str) and v.strip():
            out.append(v.strip())
    paths = inp.get("paths")
    if isinstance(paths, list):
        out.extend(str(p).strip() for p in paths if p)

    # args_hint 形如 "(path: Config/DefaultEngine.ini)" 或裸路径
    if not out and args_hint:
        m = _re.search(r"\((?:path|file_path|filePath|file|filename|paths):\s*([^)]+)\)", args_hint)
        if m:
            raw = m.group(1).strip()
            out.extend(p.strip() for p in raw.split(",") if p.strip())
        elif short in _FILE_TOUCH_TOOLS or (
            not _is_non_path_hint(args_hint) and any(c in args_hint for c in ("/", "\\"))
        ):
            out.append(args_hint.strip())

    # 非文件工具且无路径 → 忽略
    if short not in _FILE_TOUCH_TOOLS and tool not in _FILE_TOUCH_TOOLS:
        # 仍接受明确带路径的入参（MCP 写文件等）
        if not out:
            return []
    return out


def _to_repo_rel_path(path: str, repo_root: str = "") -> str:
    """绝对路径 → 仓库相对路径；去掉前导 / 与 ./"""
    p = (path or "").replace("\\", "/").strip().strip("`\"'")
    if not p:
        return ""
    root = (repo_root or "").replace("\\", "/").rstrip("/")
    if root and p.lower().startswith(root.lower() + "/"):
        p = p[len(root) + 1:]
    elif root and p.lower() == root.lower():
        return ""
    # /Config/foo.ini → Config/foo.ini（避免被当成绝对路径）
    while p.startswith("./"):
        p = p[2:]
    p = p.lstrip("/")
    return p


def _build_touched_files_block(paths: list[str], repo_root: str = "") -> str:
    """生成追加到助手回复的「涉及文件」段落（完整相对路径，便于点击打开）。"""
    seen = set()
    normed = []
    for raw in paths:
        rel = _to_repo_rel_path(raw, repo_root)
        if not rel or rel in seen:
            continue
        # 过滤明显非文件的噪声
        if len(rel) > 260 or _looks_like_command(rel) or _TEMP_CHAT_IMAGE.search(rel):
            continue
        seen.add(rel)
        normed.append(rel)
    if not normed:
        return ""
    lines = "\n".join(f"- `{p}`" for p in normed)
    return f"\n\n---\n📁 **涉及文件（完整路径）**\n{lines}\n"
