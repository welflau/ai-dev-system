"""Prepare one provider command without logging user input or credentials."""
from contextlib import ExitStack
from dataclasses import dataclass, field
import logging
import os
from pathlib import Path
import tempfile

import database
from llm.cli.adapters import _CLI_ADAPTERS, cli_needs_repo_cwd
from repositories import projects

logger = logging.getLogger("llm")
_RESUMABLE = {"claude", "claude-internal", "codebuddy", "tclaude", "cursor", "agy"}


async def _working_directory(context):
    if context.project_id and cli_needs_repo_cwd(context.agent_type or "", context.action or "", bool(context.skill_io)):
        try:
            project = await projects.find_repo_location(database.db, context.project_id)
            path = (project or {}).get("git_repo_path")
            if path and os.path.isdir(path):
                return path, True
        except Exception as exc:
            logger.debug("CLI cwd 查询失败，使用隔离目录: %s", exc)
    isolated = Path(tempfile.gettempdir()) / "ads_cli_pure_gen"
    isolated.mkdir(parents=True, exist_ok=True)
    return str(isolated), False


def _remove_temporary(path):
    if not path:
        return
    try:
        Path(path).unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("未能清理 CLI 临时文件: %s", exc)


@dataclass(repr=False)
class Launch:
    args: list
    cwd: str
    use_stdin: bool
    streaming: bool
    stdin_data: bytes | None
    env: dict = field(repr=False)
    cleanup: ExitStack = field(repr=False)
    agy_project_prompt: str | None = field(default=None, repr=False)


async def prepare_cli(client, messages, context, resume_session_id=""):
    kind = client.cli_type
    adapter = _CLI_ADAPTERS.get(kind, _CLI_ADAPTERS["custom"])
    prompt = client._messages_to_prompt(messages)
    prefix = client._resolve_cmd(client.cli_cmd, kind)
    cwd, has_project_cwd = await _working_directory(context)
    project_acp = kind == "agy" and has_project_cwd and context.action == "chat_stream"
    args = prefix + (["acp"] if project_acp else adapter["build_cmd"](client.cli_cmd, client.cli_model, prompt)[1:])
    if (kind == "codebuddy" and context.agent_type == "DevAgent"
            and not cli_needs_repo_cwd("DevAgent", context.action or "", bool(context.skill_io))):
        # These calls consume the candidate source supplied in the prompt. Inspecting the
        # empty CLI cwd invented a different project; writing there can't deliver a file.
        args += ["--tools=", "--strict-mcp-config", "--max-turns", "1",
                 "--append-system-prompt",
                 "This is a single text-generation turn inside ADS. The user message supplies "
                 "the project context. Return the requested source file or JSON directly in your "
                 "final answer. No tools are available; do not emit tool-call markup or request "
                 "filesystem inspection."]
    if resume_session_id and kind in _RESUMABLE and not project_acp:
        args += ["--resume", resume_session_id]
    env = os.environ.copy()
    if kind in ("codebuddy", "claude", "claude-internal"):
        env["CODEBUDDY_API_KEY_DISABLED"] = "1"
    stdin_data = None
    if not project_acp:  # ACP keeps stdin open for JSON-RPC and permission responses.
        if encode := adapter.get("encode_stdin"):
            stdin_data = encode(prompt)
        elif adapter["stdin"]:
            stdin_data = client._messages_to_stdin(messages)
    with ExitStack() as files:
        settings_args, settings_file = client._build_settings_args(kind, cwd)
        files.callback(_remove_temporary, settings_file)
        args += settings_args or []
        if adapter.get("prompt_as_arg"):
            arg, prompt_file = client._prepare_prompt_arg(args, prompt)
            files.callback(_remove_temporary, prompt_file)
            args.append(arg)
        logger.info("CLI 调用: type=%s prompt_len=%d resume=%s", kind, len(prompt), bool(resume_session_id))
        return Launch(args, cwd, adapter["stdin"], adapter.get("streaming", False),
                      stdin_data, env, files.pop_all(), prompt if project_acp else None)
