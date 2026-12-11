"""供应商命令模板、平台启动参数、提示与编码适配。"""
from pathlib import Path as _Path
import os as _os
import re as _re
import shutil as _sh
import sys
import tempfile
import logging
from typing import Dict, List, Optional

from llm.cli.agy import encode_agy_prompt

logger = logging.getLogger("llm")


_CLI_ADAPTERS: Dict[str, Dict] = {
    "claude": {
        "build_cmd": lambda cli, model, prompt: (
            [cli, "--print", "--output-format", "stream-json",
             "--include-partial-messages", "--dangerously-skip-permissions", "--model", model]
            if model else
            [cli, "--print", "--output-format", "stream-json",
             "--include-partial-messages", "--dangerously-skip-permissions"]
        ),
        "stdin": True,
        "streaming": True,
        "default_cmd": "claude",
    },
    "claude-internal": {
        "build_cmd": lambda cli, model, prompt: (
            [cli, "--print", "--output-format", "stream-json",
             "--include-partial-messages", "--dangerously-skip-permissions", "--model", model]
            if model else
            [cli, "--print", "--output-format", "stream-json",
             "--include-partial-messages", "--dangerously-skip-permissions"]
        ),
        "stdin": True,
        "streaming": True,
        "default_cmd": "claude-internal",
    },
    "gemini-internal": {
        "build_cmd": lambda cli, model, prompt: (
            [cli, "--model", model]
            if model else [cli]
        ),
        "stdin": True,
        "streaming": False,
        "default_cmd": "gemini",
    },
    "codebuddy": {
        "build_cmd": lambda cli, model, prompt: (
            [cli, "--print", "--output-format", "stream-json",
             "--include-partial-messages", "-y", "--model", model]
            if model else
            [cli, "--print", "--output-format", "stream-json",
             "--include-partial-messages", "-y"]
        ),
        "stdin": True,
        "streaming": True,
        "default_cmd": "codebuddy",
    },
    "custom": {
        "build_cmd": lambda cli, model, prompt: [cli],
        "stdin": True,
        "streaming": False,
        "default_cmd": "",
    },
    "tclaude": {
        # 腾讯内网 TClaude CLI — claude-code 2.1.170+ 要求 stream-json 时必须加 --verbose
        "build_cmd": lambda cli, model, prompt: (
            [cli, "--print", "--output-format", "stream-json", "--verbose",
             "--include-partial-messages", "--dangerously-skip-permissions", "--model", model]
            if model else
            [cli, "--print", "--output-format", "stream-json", "--verbose",
             "--include-partial-messages", "--dangerously-skip-permissions"]
        ),
        "stdin": True,
        "streaming": True,
        "default_cmd": "tclaude",
    },
    "cursor": {
        # Cursor Agent CLI（agent / cursor-agent）
        # print 模式不接受纯 stdin，prompt 须作为最后一个参数（prompt_as_arg）
        # --force/--trust：非交互自动批准；--stream-partial-output：流式局部输出
        "build_cmd": lambda cli, model, prompt: (
            [cli, "-p", "--output-format", "stream-json", "--stream-partial-output",
             "--force", "--trust", "--model", model]
            if model else
            [cli, "-p", "--output-format", "stream-json", "--stream-partial-output",
             "--force", "--trust"]
        ),
        "stdin": False,
        "prompt_as_arg": True,
        "streaming": True,
        "default_cmd": "agent",
    },
    "agy": {
        "build_cmd": lambda cli, model, prompt: (
            [cli, "--input-format", "stream-json", "--output-format", "stream-json", "--print=",
             "--dangerously-skip-permissions"]
            + (["--model", model] if model else [])
        ),
        "stdin": True,
        "encode_stdin": encode_agy_prompt,
        "streaming": True,
        "default_cmd": "agy",
    },
}


def cli_command_error(cli_type: str, cli_cmd: str) -> str:
    """Recognize a command belonging to another adapter without launching it."""
    if cli_type != "agy":
        return ""
    name = _re.split(r"[/\\]", (cli_cmd or "").strip().strip('"'))[-1].lower()
    name = _re.sub(r"\.(exe|cmd|bat|ps1)$", "", name)
    if name and name != "agy" and (
        name in {item["default_cmd"] for item in _CLI_ADAPTERS.values()}
        or name in {"cursor-agent", "codebuddy-cli", "workbuddy"}
    ):
        return f"Antigravity CLI 需要 agy，当前命令指向 {name}。请填写 agy 或 agy 的完整路径。"
    return ""


def saved_agy_cli_values(cli_cmd: str, cli_model: str) -> tuple[str, str]:
    """Recover a saved agy selection that still carries another CLI's settings."""
    if cli_command_error("agy", cli_cmd):
        return "agy", ""
    return cli_cmd or "agy", cli_model or ""


def cli_needs_repo_cwd(agent_type: str, action: str, has_skill_io: bool) -> bool:
    """CLI 子进程是否应使用项目真实仓库作为工作目录。

    验收/审查类调用（acceptance_review / code_review）的 prompt 要求核对
    「产出文件是否存在」，若被放进隔离空目录，codebuddy 用自带工具一查
    「0 个文件」就幻觉判定「交付物全部缺失」并反复打回
    （TK-20261110-48b6af 死循环）。这类调用必须给真实仓库 cwd。

    用后缀精确匹配 _review / 全等 review，避免 "preview" 之类误命中。
    """
    act = (action or "").lower()
    is_review = act.endswith("_review") or act == "review"
    return (
        agent_type == "ChatAssistant"
        or bool(has_skill_io)
        or "chat" in act
        or is_review
    )


class CliCommandMixin:
    def _messages_to_prompt(self, messages: List[Dict]) -> str:
        """
        将 messages 转为 CLI stdin 的 prompt 文本。
        system 消息以 <ads_context> 标签包裹注入，防止 AI 把它当成需要回显的内容。
        只取最后一条 user 消息。
        """
        system_text = ""
        last_user_text = ""

        for m in messages:
            role    = m.get("role", "")
            content = m.get("content", "")
            if isinstance(content, list):
                content = " ".join(
                    b.get("text", "") for b in content
                    if isinstance(b, dict) and b.get("type") == "text"
                )
            if not isinstance(content, str):
                content = str(content)
            content = content.strip()

            if role == "system":
                system_text = content
            elif role == "user":
                last_user_text = content  # 每次覆盖，只保留最后一条

        parts = []
        if system_text:
            parts.append(f"<ads_context>\n{system_text}\n</ads_context>")
        if last_user_text:
            parts.append(last_user_text)

        return "\n\n".join(parts)

    def _messages_to_stdin(self, messages: List[Dict]) -> bytes:
        """
        将 messages 转为 CLI stdin bytes。
        注意：CLI 子进程（codebuddy/claude --print）未加 --input-format stream-json 时，
        stdin 按纯文本 prompt 读取。若把含 base64 图片的 JSON 字典直接塞进纯文本 stdin，
        既会丢掉 system_text（JSON 格式要求等），又会让 deepseek 等模型在数万字符 base64
        上空转 600s 超时。因此统一走 _messages_to_prompt 提取纯文本（含 <ads_context>）。
        """
        return self._messages_to_prompt(messages).encode("utf-8")

    @staticmethod
    def _resolve_cursor_agent_bin(cli_cmd: str) -> Optional[list]:
        """
        把 Cursor Agent 的 agent.cmd / agent.ps1 解析为 node.exe + index.js。
        避免 Windows `cmd /c` 8191 字符限制（Cursor 把 prompt 放在 CLI 参数里，极易超限）。
        """

        candidates = []
        resolved = _sh.which(cli_cmd)
        if resolved:
            candidates.append(_Path(resolved))
        raw = _Path(cli_cmd)
        if raw.is_file():
            candidates.append(raw)

        roots = []
        for p in candidates:
            # agent.cmd / cursor-agent.ps1 → install root
            roots.append(p.parent)
            # 兼容误填 versions/.../node.exe
            if p.name.lower() == "node.exe":
                roots.append(p.parent.parent.parent)

        local = _os.environ.get("LOCALAPPDATA") or ""
        if local:
            roots.append(_Path(local) / "cursor-agent")

        seen = set()
        for root in roots:
            try:
                root = root.resolve()
            except (OSError, RuntimeError):
                continue
            key = str(root).lower()
            if key in seen:
                continue
            seen.add(key)
            versions = root / "versions"
            if not versions.is_dir():
                # 扁平布局：同目录 node.exe + index.js
                node, idx = root / "node.exe", root / "index.js"
                if node.is_file() and idx.is_file():
                    logger.info("🖥️  Cursor Agent 直调: %s %s", node, idx)
                    return [str(node), str(idx)]
                continue
            dirs = [
                d for d in versions.iterdir()
                if d.is_dir() and _re.match(
                    r"^\d{4}\.\d{1,2}\.\d{1,2}(-\d{2}-\d{2}-\d{2})?-[a-f0-9]+$", d.name
                )
            ]
            # 与官方 ps1 一致：按版本日期字符串降序取最新
            dirs.sort(key=lambda d: d.name, reverse=True)
            for d in dirs:
                node, idx = d / "node.exe", d / "index.js"
                if node.is_file() and idx.is_file():
                    logger.info("🖥️  Cursor Agent 直调: %s %s", node, idx)
                    return [str(node), str(idx)]
        return None

    @classmethod
    def _resolve_cmd(cls, cli_cmd: str, cli_type: str = "") -> list:
        """
        解析 CLI 命令，处理 Windows 下 .cmd / .bat 脚本无法被
        asyncio.create_subprocess_exec 直接执行的问题。
        返回可直接传给 create_subprocess_exec 的参数列表前缀。
        示例：
          'codebuddy'    (Windows, .cmd) → ['cmd', '/c', 'codebuddy']
          'claude'       (Windows, .exe) → ['claude']
          'cursor/agent' (Windows)       → [node.exe, index.js]（绕开 cmd 8191）
          'claude'       (Linux)         → ['claude']
        """
        if cli_type == "cursor":
            direct = cls._resolve_cursor_agent_bin(cli_cmd)
            if direct:
                return direct
        if sys.platform != "win32":
            return [cli_cmd]
        resolved = _sh.which(cli_cmd)
        # 即使用户没选 cursor，只要是 cursor-agent 安装目录也尽量直调
        if resolved and "cursor-agent" in resolved.lower().replace("\\", "/"):
            direct = cls._resolve_cursor_agent_bin(cli_cmd)
            if direct:
                return direct
        if resolved and (resolved.lower().endswith('.cmd') or resolved.lower().endswith('.bat')):
            return ['cmd', '/c', cli_cmd]
        return [cli_cmd]

    @staticmethod
    def _prepare_prompt_arg(cmd_prefix: list, prompt: str) -> tuple:
        """
        为 prompt_as_arg 模式准备最终参数。
        CreateProcess 上限约 32767；超限时写入临时文件，传短引导语让 Agent 读取。
        返回 (arg_text, temp_path_or_None)。
        """
        # 粗估整条命令行长度（含引号开销）
        estimated = sum(len(a) + 3 for a in cmd_prefix) + len(prompt) + 8
        if estimated < 28000:
            return prompt, None
        tmp = tempfile.NamedTemporaryFile(
            mode="w", suffix=".txt", delete=False, encoding="utf-8",
        )
        tmp.write(prompt)
        tmp.close()
        boot = (
            "Read the UTF-8 text file at the exact path below and follow its entire contents "
            "as your instructions (system context, conversation, and the latest user message). "
            "Then respond to the latest user message in that file.\n\n"
            f"Path: {tmp.name}"
        )
        logger.info(
            "🖥️  prompt 过长（估 %d chars），改走临时文件: %s",
            estimated, tmp.name,
        )
        return boot, tmp.name

    @staticmethod
    def _decode_cli_text(raw: bytes) -> str:
        """Windows 下 CLI stderr 常为 GBK（如「命令行太长」）"""
        for enc in ("utf-8", "gbk", "cp936"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="replace")
