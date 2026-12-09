"""CLI 模型列表、本机已同步的列表和运行期刷新。"""
from pathlib import Path
import asyncio as _asyncio
import re as _re
import shutil as _sh
import json
import logging
from typing import Any, Dict

from llm.cli.adapters import _CLI_ADAPTERS, cli_command_error
from llm.cli.runner import create_background_process

logger = logging.getLogger("llm")


# ==================== CLI 适配表 ====================
# 每个 cli_type 描述如何把 (cli_cmd, model, prompt) 组装成子进程调用
# build_cmd(cli, model, prompt) -> list[str]
# stdin=True 表示 prompt 通过 stdin 传入
# prompt_as_arg=True 表示 prompt 作为最后一个 CLI 参数追加（Cursor Agent 等）
#
# 各工具默认可执行文件名（在 PATH 中直接可用时）：
#   claude           → claude
#   claude-internal  → claude  （腾讯内网版 Claude Code，同二进制，通过模型名区分）
#   gemini-internal  → gemini  （腾讯内网版 Gemini CLI）
#   codebuddy        → codebuddy
#   cursor           → agent   （Cursor Agent CLI，也可填 cursor-agent）
#   agy              → agy     （Antigravity CLI）
#   custom           → 用户自定义
#
# 各工具支持的模型列表（前端下拉联动，后端仅做透传，无需枚举校验）：
CLI_MODEL_OPTIONS: Dict[str, list] = {
    "claude": [
        # Claude 官方 CLI 支持的模型（来源：claude --model 选择界面）
        "claude-sonnet-4-6",
        "claude-sonnet-4-6-1m",
        "claude-opus-4-8",
        "claude-opus-4-8-1m",
        "claude-opus-4-7",
        "claude-opus-4-7-1m",
        "claude-opus-4-6",
        "claude-opus-4-6-1m",
        "claude-haiku-4-5",
    ],
    "claude-internal": [
        # 腾讯内网 Claude Code 可用模型（同 claude 二进制，模型名区分）
        "claude-sonnet-4-6",
        "claude-sonnet-4-6-1m",
        "claude-opus-4-8",
        "claude-opus-4-8-1m",
        "claude-haiku-4-5",
    ],
    "gemini-internal": [
        # 腾讯内网 Gemini CLI 可用模型
        "gemini-3.1-pro",
        "gemini-3.5-flash",
        "gemini-2.5-pro",
    ],
    "codebuddy": [
        # CodeBuddy CLI 可用模型（来源：codebuddy 最新同步列表）
        "claude-sonnet-5",
        "claude-sonnet-5-1m",
        "claude-sonnet-4.6",
        "claude-opus-5.5",
        "claude-sonnet-5.5",
        "claude-opus-5",
        "claude-opus-4.8-1m",
        "claude-opus-4.7-1m",
        "claude-opus-4.6-1m",
        "gemini-3.1-pro",
        "gemini-3.5-flash",
        "gpt-6-astra",
        "gpt-6.1-sol",
        "gpt-6-sol",
        "gpt-6-luna",
        "gpt-5.6-sol",
        "gpt-5.6-terra",
        "gpt-5.6-luna",
        "glm-5.3-ioa",
        "glm-5.3-flash-ioa",
        "glm-5.3-flashx",
        "glm-5.2-ioa",
        "glm-5.2-internal-ioa",
        "minimax-m3.1-flash",
        "minimax-m3-ioa",
        "minimax-m2.7-ioa",
        "kimi-k3-ioa",
        "kimi-k2.8-preview",
        "hy4-preview-ioa",
        "hy3-ioa",
        "echo",
        "deepseek-v4.1-flash",
        "deepseek-v4-pro-ioa",
        "mimo-v2.6-pro",
    ],
    "custom": [],   # 自定义工具不预设模型列表
    "tclaude": [
        # 腾讯内网 TClaude CLI 可用模型（来源：tclaude v0.0.7 /model 命令）
        "claude-sonnet-4-6",
        "claude-sonnet-4-6[1m]",
        "claude-opus-4-8[1m]",
        "claude-opus-4-7[1m]",
        "claude-opus-4-6[1m]",
        "claude-haiku-4-5",
        "claude-hy3-preview",
    ],
    "cursor": [
        # Cursor Agent CLI（来源：agent --list-models，精选常用项）
        "auto",
        "composer-2.5",
        "composer-2.5-fast",
        "cursor-grok-4.5-high",
        "cursor-grok-4.5-medium",
        "cursor-grok-4.5-high-fast",
        "claude-sonnet-5-thinking-high",
        "claude-opus-5-thinking-high",
        "claude-opus-4-8-thinking-high",
        "claude-4.6-sonnet-medium-thinking",
        "gpt-5.6-sol-medium",
        "gpt-5.6-terra-medium",
        "gpt-5.5-high",
        "gpt-5.3-codex",
        "gemini-3.1-pro",
        "gemini-3.5-flash",
    ],
    "agy": [
        # `agy models` 的模型 ID；实际可用项可从本机 CLI 刷新。
        "gemini-4-hydrogen-high",
        "gemini-4-hydrogen-xhigh",
        "gemini-4-hydrogen-medium",
        "gemini-4-hydrogen-low",
    ],
}

# 运行时刷新缓存：覆盖 CLI_MODEL_OPTIONS 中对应 cli_type（进程内有效）
_CLI_MODEL_RUNTIME: Dict[str, list] = {}


def _read_codebuddy_local_models() -> list:
    """从 ~/.codebuddy/local_storage 读取 CodeBuddy 已同步的最新模型列表（毫秒级）。"""
    try:
        ls_dir = Path.home() / ".codebuddy" / "local_storage"
        if not ls_dir.is_dir():
            return []
        for info_file in sorted(ls_dir.glob("*.info"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                if info_file.stat().st_size > 200_000:
                    continue
                raw = info_file.read_text(encoding="utf-8", errors="replace").strip()
                if not raw.startswith("["):
                    continue
                arr = json.loads(raw)
                if not isinstance(arr, list) or not arr:
                    continue
                data = arr[0].get("data") if isinstance(arr[0], dict) else None
                if not isinstance(data, dict):
                    continue
                agents = data.get("agents")
                if isinstance(agents, list) and agents:
                    models = agents[0].get("models") if isinstance(agents[0], dict) else None
                    if isinstance(models, list) and models:
                        seen = set()
                        out = []
                        for m in models:
                            if isinstance(m, str) and m.strip() and m.strip() not in seen:
                                seen.add(m.strip())
                                out.append(m.strip())
                        if out:
                            return out
            except Exception:
                continue
    except Exception:
        pass
    return []


def get_cli_model_options() -> Dict[str, list]:
    """内置列表 + 本机 CLI 同步缓存 + 用户刷新后的运行时覆盖"""
    out = {k: list(v) for k, v in CLI_MODEL_OPTIONS.items()}
    cb_local = _read_codebuddy_local_models()
    if cb_local:
        out["codebuddy"] = cb_local
    out.update(_CLI_MODEL_RUNTIME)
    return out


def _parse_cursor_list_models(text: str) -> list:
    """解析 `agent --list-models`：`id - Display Name`"""
    models = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.lower().startswith("available") or line.lower().startswith("tip:"):
            continue
        m = _re.match(r"^([A-Za-z0-9][\w.\-\[\]=,]*)\s+-\s+", line)
        if m:
            models.append(m.group(1))
    return models


def _parse_agy_list_models(text: str) -> list:
    """`agy models` 输出模型 ID、制表符、展示名。"""
    models = []
    for line in text.splitlines():
        name, sep, label = line.partition("\t")
        if sep and label.strip() and _re.fullmatch(r"[A-Za-z0-9][\w.\-]*", name.strip()):
            models.append(name.strip())
    return list(dict.fromkeys(models))


def _parse_help_supported_models(text: str) -> list:
    """
    解析 codebuddy/claude 类 --help 中的模型枚举，例如：
      Currently supported: (claude-sonnet-4.6, gpt-5.5, ...)
    """
    models = []
    # 英文
    for m in _re.finditer(
        r"(?:Currently supported|supported models?|Available models?)\s*[:：]?\s*\(([^)]+)\)",
        text or "",
        flags=_re.I | _re.S,
    ):
        for part in m.group(1).split(","):
            name = part.strip().strip("'\"")
            if name and _re.match(r"^[A-Za-z0-9]", name):
                models.append(name)
    # 去重保序
    seen = set()
    out = []
    for x in models:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


_CB_BG_REFRESH_TASK = None


async def _run_cli_model_subprocess(query_cmd: list, cli_type: str, timeout: int, decode) -> list:
    proc = await create_background_process(
        *query_cmd,
        stdout=_asyncio.subprocess.PIPE,
        stderr=_asyncio.subprocess.PIPE,
    )
    stdout, stderr = await _asyncio.wait_for(proc.communicate(), timeout=timeout)
    text = decode(stdout or b"") + "\n" + decode(stderr or b"")
    if cli_type == "cursor":
        models = _parse_cursor_list_models(text)
    else:
        models = _parse_help_supported_models(text)
    if models:
        _CLI_MODEL_RUNTIME[cli_type] = models
        logger.info("🖥️  CLI 模型列表已刷新: type=%s count=%d", cli_type, len(models))
    return models


async def refresh_models(cli_type: str, cli_cmd: str, *, resolve_cmd, decode) -> Dict[str, Any]:
    """
    向本地 CLI 查询可用模型列表。
    返回 {ok, models, source, message}；source=live|builtin。
    """
    global _CB_BG_REFRESH_TASK

    cli_type = (cli_type or "").strip() or "claude"
    adapter = _CLI_ADAPTERS.get(cli_type) or _CLI_ADAPTERS.get("custom") or {}
    cmd_name = (cli_cmd or "").strip() or adapter.get("default_cmd") or cli_type
    builtin = list(CLI_MODEL_OPTIONS.get(cli_type) or [])
    if error := cli_command_error(cli_type, cmd_name):
        return {"ok": False, "models": builtin, "source": "builtin", "message": error}

    if cli_type == "custom":
        return {
            "ok": True,
            "models": [],
            "source": "builtin",
            "message": "自定义 CLI 无标准模型列表，请手动填写模型名",
        }

    # 组装查询命令
    cmd_prefix = resolve_cmd(cmd_name, cli_type)
    if cli_type == "cursor":
        query_cmd = cmd_prefix + ["--list-models"]
        timeout = 45
    elif cli_type == "agy":
        query_cmd = cmd_prefix + ["models"]
        timeout = 45
    else:
        # codebuddy / claude / tclaude：从 --help 解析 Currently supported
        query_cmd = cmd_prefix + ["--help"]
        timeout = 120

    # CodeBuddy 的 --help 启动需联网耗时 ~30s，但其已同步模型缓存在 ~/.codebuddy/local_storage；
    # 优先毫秒级读取本地同步缓存返回，同时后台异步跑一次 --help 保持缓存最新。
    if cli_type == "codebuddy":
        cb_local = _read_codebuddy_local_models()
        if cb_local:
            _CLI_MODEL_RUNTIME["codebuddy"] = cb_local
            if (_CB_BG_REFRESH_TASK is None or _CB_BG_REFRESH_TASK.done()) and _sh.which(cmd_name):
                async def _bg():
                    try:
                        await _run_cli_model_subprocess(query_cmd, "codebuddy", timeout, decode)
                    except Exception:
                        pass
                _CB_BG_REFRESH_TASK = _asyncio.create_task(_bg())
            return {
                "ok": True,
                "models": cb_local,
                "source": "live",
                "message": f"已同步 {len(cb_local)} 个模型（来自 CLI 本地同步配置）",
            }

    if not _sh.which(cmd_name) and cli_type != "cursor":
        # cursor 可能已解析到 node.exe，which(agent) 仍可用；找不到则回退内置
        if not (cli_type == "cursor" and len(cmd_prefix) >= 2):
            return {
                "ok": False,
                "models": builtin,
                "source": "builtin",
                "message": f"找不到 CLI 工具: {cmd_name}，已返回内置列表",
            }

    try:
        proc = await create_background_process(
            *query_cmd,
            stdout=_asyncio.subprocess.PIPE,
            stderr=_asyncio.subprocess.PIPE,
        )
        stdout, stderr = await _asyncio.wait_for(proc.communicate(), timeout=timeout)
        text = decode(stdout or b"") + "\n" + decode(stderr or b"")
    except _asyncio.TimeoutError:
        return {
            "ok": False,
            "models": builtin,
            "source": "builtin",
            "message": f"查询超时（{timeout}s），已返回内置列表",
        }
    except FileNotFoundError:
        return {
            "ok": False,
            "models": builtin,
            "source": "builtin",
            "message": f"找不到可执行文件: {cmd_name}，已返回内置列表",
        }
    except Exception as e:
        return {
            "ok": False,
            "models": builtin,
            "source": "builtin",
            "message": f"查询失败: {e}，已返回内置列表",
        }

    if cli_type == "cursor":
        models = _parse_cursor_list_models(text)
    elif cli_type == "agy":
        models = _parse_agy_list_models(decode(stdout or b"")) if proc.returncode == 0 else []
    else:
        models = _parse_help_supported_models(text)

    if not models:
        return {
            "ok": False,
            "models": builtin,
            "source": "builtin",
            "message": "未能从 CLI 输出解析出模型，已返回内置列表",
        }

    _CLI_MODEL_RUNTIME[cli_type] = models
    logger.info("🖥️  CLI 模型列表已刷新: type=%s count=%d", cli_type, len(models))
    return {
        "ok": True,
        "models": models,
        "source": "live",
        "message": f"已从 CLI 刷新 {len(models)} 个模型",
    }
