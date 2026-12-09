"""按本轮上下文生成 CLI 使用的 MCP 设置参数。"""
import config
from pathlib import Path as _Path
import json as _json
import os as _os
import shutil as _shutil
import sys as _sys
import tempfile
import logging
from typing import Optional

from agy_project_files_mcp import PROJECT_FILES_SERVER, project_files_command
from ue_ucp_deploy import is_ue_project_path

logger = logging.getLogger("llm")
_UE_FILE_SEARCH = (
    "This ADS workspace contains an Unreal project. To locate files, use "
    "mcp__ads_project_files__find_project_files. When asked to read or find a Blueprint, ABP, "
    "or other Unreal asset, verify the file path before replying, even if no Unreal Editor tool "
    "is available. Use verified paths already listed in the ADS project context or call the tool. "
    "For Unreal assets, set directory to the "
    "repository-relative Content directory from the ADS project context, or a narrower known directory. "
    "Set pattern to a filename or filename glob without directories, for example "
    "ABP*Player*Main*.uasset for the main character. Do not do recursive file "
    "discovery with Bash, Grep, or other tools. If the result is truncated and the target is missing, "
    "narrow the search. Finding a .uasset does not read its Blueprint graph."
)


def _add_project_servers(cwd, mcp_servers):
    # ── 项目级：合并项目配置 + 自动嗅探到的项目 MCP ──
    if cwd:
        try:
            from mcp_client import _load_project_mcp_config, _detect_transport
            proj_mcps = _load_project_mcp_config(cwd, include_user=False)
            for s_name, s_cfg in proj_mcps.items():
                if not s_cfg.get("enabled", True):
                    continue
                if s_name in mcp_servers:
                    continue
                transport = _detect_transport(s_cfg)
                if transport == "stdio" and s_cfg.get("command"):
                    entry: dict = {"command": s_cfg["command"]}
                    if s_cfg.get("args"):
                        entry["args"] = s_cfg["args"]
                    if s_cfg.get("env"):
                        entry["env"] = s_cfg["env"]
                    mcp_servers[s_name] = entry
                elif transport in ("http", "sse") and s_cfg.get("url"):
                    entry = {"type": transport, "url": s_cfg["url"]}
                    if s_cfg.get("headers"):
                        entry["headers"] = s_cfg["headers"]
                    mcp_servers[s_name] = entry
        except Exception as e:
            logger.warning("🖥️  CLI MCP 注入：读取项目 MCP 配置失败: %s", e)


def build_settings_args(cli_type: str, cwd: Optional[str], context) -> tuple:
    """
    为 claude/codebuddy CLI 构建 --settings 参数。

    关键：结构化单次调用（如 ActionNode 的 write_prd / plan_code_change / _modify_file /
    reflect / code_review / acceptance_review）只需要纯文本生成，**禁止给 CLI 开工具和 MCP**！
    否则 codebuddy 会在每次修改文件时自主调 Bash / Read / git status / git log 空转几十轮，
    把一次 10 秒的文本改写拖成 3~11 分钟（60,000 行 stdout）。
    只有聊天助手（ChatAssistant）或显式带 skill_io 的调用才挂载 MCP 与工具。
    """
    if cli_type not in ("claude", "claude-internal", "codebuddy", "tclaude"):
        logger.debug("🖥️  CLI MCP 注入跳过：cli_type=%s 不支持 --settings", cli_type)
        return [], None

    _act = (context.action or "").lower()
    _agent = (context.agent_type or "")
    _is_pure_generation = (
        _agent != "ChatAssistant"
        and not context.skill_io
        and "chat" not in _act
    )
    if _is_pure_generation:
        # 纯文本/JSON 生成不挂载 ads-data MCP，防止 CLI 代理调 MCP 工具空转。
        # 注意：cwd 由调用方独立决定（cli_needs_repo_cwd），验收/审查类会用
        # 真实仓库 cwd 让 CLI 自带工具能核到真实文件；其余纯生成走隔离空目录。
        return [], None


    # ── 全局默认：始终注入 ads-data MCP server ──
    _backend_dir = _Path(__file__).resolve().parents[2]
    _python_exe  = _sys.executable
    # 取当前 LLM 上下文的 project_id，注入给 MCP server 作默认值
    _ctx_project_id = context.project_id or ""

    try:
        _db_path = str(getattr(config.settings, "DB_PATH", "") or (_backend_dir / "data" / "ai_dev_system.db"))
        _ads_port = int(getattr(config.settings, "PORT", 8000) or 8000)
    except Exception:
        _db_path = str(_backend_dir / "data" / "ai_dev_system.db")
        _ads_port = 8000
    mcp_servers: dict = {
        "ads-data": {
            "command": _python_exe,
            "args": [str(_backend_dir / "ads_data_mcp_server.py")],
            "env": {
                "ADS_DB_PATH": _db_path,
                "DB_PATH": _db_path,
                # 跟随后端实际端口（.env PORT 可改），硬编码 8000 会在换端口后
                # 导致 CLI 的 MCP 回调全部打到旧端口而超时
                "ADS_BASE_URL": f"http://localhost:{_ads_port}",
                "ADS_PROJECT_ID": _ctx_project_id,
                "ADS_SESSION_ID": context.session_id or "",
            },
        }
    }

    use_ue_file_search = False
    if cli_type == "codebuddy" and _act == "chat_stream" and _ctx_project_id and cwd:
        try:
            if is_ue_project_path(cwd):
                command, *args = project_files_command(cwd)
                mcp_servers[PROJECT_FILES_SERVER] = {"command": command, "args": args}
                use_ue_file_search = True
        except (OSError, ValueError):
            logger.debug("CodeBuddy 项目文件搜索不可用", exc_info=True)

    # ── skill_io MCP：SkillRunner 正在跑 skill 时注入 ──
    # CLI 分支不传 tools（证据见 tests/skills/test_cli_mode_tool_gap.py），
    # skill 声明的 write_file / read_file / gen_image 对 CLI 完全不可见，
    # 它会改用原生 Write —— 相对路径基于 cwd(=仓库根)，而产出目录在
    # artifacts/{req}/{ticket}/{kind}/，于是 _collect_outputs 扫不到，
    # 一律 partial 且无任何报错。包成 MCP 是唯一能让 CLI 命名调用的途径。
    _skill_io = context.skill_io
    if _skill_io and _skill_io.get("output_root"):
        _env = {
            "SKILL_OUTPUT_ROOT": _skill_io["output_root"],
            "SKILL_REPO": _skill_io.get("repo") or cwd or "",
            "SKILL_BACKEND_DIR": str(_backend_dir),
        }
        if _skill_io.get("allowed_exts"):
            _env["SKILL_ALLOWED_EXTS"] = ",".join(_skill_io["allowed_exts"])
        if _skill_io.get("image_subdir"):
            _env["SKILL_IMAGE_SUBDIR"] = _skill_io["image_subdir"]
        if _skill_io.get("tools"):
            _env["SKILL_TOOLS"] = ",".join(
                str(t).split(":", 1)[0] for t in _skill_io["tools"] if str(t).strip()
            )
        if _skill_io.get("knowledge_root"):
            _env["SKILL_KNOWLEDGE_ROOT"] = str(_skill_io["knowledge_root"])
        if _skill_io.get("write_mode"):
            _env["SKILL_WRITE_MODE"] = str(_skill_io["write_mode"])
        for _k in ("project_id", "ticket_id", "ticket_title", "requirement_id", "session_id", "skill_id", "dispatch_run_id"):
            if _skill_io.get(_k):
                _env[f"SKILL_{_k.upper()}"] = str(_skill_io[_k])
        _env["DB_PATH"] = _db_path
        _env["ADS_DB_PATH"] = _db_path
        mcp_servers["skill_io"] = {
            "command": _python_exe,
            "args": [str(_backend_dir / "skills" / "skill_io_mcp_server.py")],
            "env": _env,
        }
        logger.info("🖥️  CLI MCP 注入：skill_io server（out=%s, tools=%s）",
                    _skill_io["output_root"], _skill_io.get("tools"))

    # ── openspec MCP：项目已 init openspec/ 且 CLI 可用时注入 ──
    # 让 CLI 模式的 Agent（codebuddy）以命名工具 mcp__openspec__new_change 调用，
    # 而非用原生 Bash 拼 openspec-cn（这样 skill 的 openspec 能力真正被命名调用）。
    if cwd:
        try:
            _os_cli = "openspec-cn" if _shutil.which("openspec-cn") else (
                "openspec" if _shutil.which("openspec") else "")
            if _os_cli and (_Path(cwd) / "openspec").is_dir():
                mcp_servers["openspec"] = {
                    "command": _python_exe,
                    "args": [str(_backend_dir / "openspec_mcp_server.py")],
                    "env": {
                        "OPENSPEC_REPO": cwd,
                        "OPENSPEC_CLI": _os_cli,
                    },
                }
                logger.info("🖥️  CLI MCP 注入：openspec server（repo=%s, cli=%s）", cwd, _os_cli)
        except Exception as _oe:
            logger.debug("🖥️  openspec MCP 注入判定失败（忽略）: %s", _oe)

    _add_project_servers(cwd, mcp_servers)

    # 构造配置文件并返回参数
    # claude/claude-internal/tclaude → --settings（mcpServers 格式）
    # codebuddy → --mcp-config（mcpServers 格式相同，参数名不同）
    try:
        tmp = tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False, encoding="utf-8"
        )
        settings_obj = {"mcpServers": mcp_servers}
        _json.dump(settings_obj, tmp, ensure_ascii=False, indent=2)
        tmp.close()
        server_names = list(mcp_servers.keys())

        if cli_type in ("codebuddy", "tclaude", "claude-internal"):
            flag = "--mcp-config"
        else:
            flag = "--settings"

        logger.info(
            "🖥️  CLI MCP 注入成功: %d 个 server [%s] → %s %s",
            len(mcp_servers), ", ".join(server_names), flag, tmp.name,
        )
        args = [flag, tmp.name]
        if use_ue_file_search:
            args += ["--disallowedTools", "Glob", "--append-system-prompt", _UE_FILE_SEARCH]
        return args, tmp.name
    except Exception as e:
        logger.warning("🖥️  CLI MCP 注入：生成临时配置文件失败: %s", e)
        return [], None
