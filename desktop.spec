# -*- mode: python ; coding: utf-8 -*-
r"""
Arda Develop System — PyInstaller 打包配置
用法：
  cd F:\A_Works\ai-dev-system
  pyinstaller desktop.spec
输出：dist/Arda-Develop-System/Arda-Develop-System.exe（目录模式，启动更快）
"""

import os
import sys
from hashlib import sha256
from pathlib import Path
from packaging.requirements import Requirement
from PyInstaller.utils.hooks import check_requirement

ROOT    = Path(SPECPATH)           # F:\A_Works\ai-dev-system
BACKEND = ROOT / "backend"
PACKAGE_NAME = "Arda-Develop-System"

# Windows 打包机与测试环境可能使用不同的 Web 框架，先按后端自己的版本约束验收。
web_mismatches = []
for line in (BACKEND / "requirements.txt").read_text(encoding="utf-8").splitlines():
    entry = line.split("#", 1)[0].strip()
    if entry and Requirement(entry).name.lower() in {"fastapi", "starlette"} and not check_requirement(entry):
        web_mismatches.append(entry)
if web_mismatches:
    raise SystemExit("Desktop build requires " + ", ".join(web_mismatches)
                     + "; install backend/requirements.txt in the build environment.")

# ── 数据文件（目标路径相对于打包根目录）────────────────────────────────────────
datas = [
    # 前端
    (str(ROOT / "frontend"),                 "frontend"),
    # 与 Python 包同级（skills.loader / sop / pack_installer 用 Path(__file__).parent）
    (str(BACKEND / "skills"),                "skills"),
    (str(BACKEND / "sop"),                   "sop"),
    (str(BACKEND / "templates"),             "templates"),
    (str(BACKEND / "config_packs"),          "config_packs"),
    (str(BACKEND / "artifacts" / "kinds.yaml"), "artifacts"),
    (str(BACKEND / "knowledge_config.yaml"), "."),
    (str(BACKEND / "mcp_servers.json"),      "."),
    # 图标
    (str(ROOT / "assets"),                   "assets"),
]

# 仅打包已存在的路径
datas = [(src, dst) for src, dst in datas if Path(src).exists()]

# ── 隐式导入（FastAPI/Uvicorn 动态加载的模块）────────────────────────────────
hiddenimports = [
    # FastAPI / Starlette
    "uvicorn.lifespan.on",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets.auto",
    "starlette.routing",
    "starlette.middleware.cors",
    "sse_starlette.sse",
    # 数据库
    "aiosqlite",
    # HTTP
    "httpx",
    "anyio",
    "anyio.abc",
    "anyio._backends._asyncio",
    # 序列化
    "yaml",
    "dotenv",
    # 后端模块（相对导入）
    "main",
    "app_runtime.lifecycle",
    "app_runtime.startup_data",
    "config",
    "database",
    "db_migrations",
    "llm.cli.stream_parser",
    "llm.cli.reader",
    "llm.cli.invocation",
    "llm.client",
    "llm.cli.adapters",
    "llm.cli.models",
    "llm.cli.settings_args",
    "llm.cli.runner",
    "llm.cli.ticket_feed",
    "llm.protocol",
    "llm.public_config",
    "llm.pricing",
    "llm.process_registry",
    "llm.routing",
    "llm.context",
    "llm.conversation_store",
    "llm.tool_prompt",
    "llm.providers.anthropic",
    "llm.providers.openai",
    "project_launch",
    "orchestrator",
    "orchestration",
    "orchestration.result_flow",
    "orchestration.result_handlers",
    "orchestration.result_handlers.context",
    "orchestration.result_handlers.architect",
    "orchestration.result_handlers.art",
    "orchestration.result_handlers.artist",
    "orchestration.result_handlers.deploy",
    "orchestration.result_handlers.dev",
    "orchestration.result_handlers.planner",
    "orchestration.result_handlers.product",
    "orchestration.result_handlers.review",
    "orchestration.result_handlers.skill",
    "orchestration.result_handlers.tester",
    "orchestration.result_handlers.ue_editor",
    "orchestration.result_handlers.ux",
    "orchestration.requirement_pipeline",
    "orchestration.rewind",
    "orchestration.sop_rules",
    "orchestration.change_flows",
    "orchestration.reporting",
    "orchestration.polling",
    "orchestration.bug_flow",
    "orchestration.agent_state",
    "orchestration.failure_counters",
    "orchestration.ticket_log",
    "orchestration.context_builder",
    "orchestration.openspec_closeout",
    "orchestration.git_persist",
    "orchestration.blocked_diagnosis",
    "orchestration.poll_cycle",
    "orchestration.context_assembly",
    "orchestration.ticket_pipeline",
    "llm_client",
    "agent_registry",
    "plugins.acceptance",
    "ci.loader",
    "ci.strategies.web",
    "ci.strategies.ue",
    "ci.strategies.default",
    "ci_pipeline",
    "actions.resolve_merge_conflict",
    "environment_state",
    "aicr",
    "scripts.skill_audit",
    "engines.ue_assets",
    "engines.ue_probe",
    "repositories.environments",
    "agents",
    "agents.chat_assistant",
    "agents.base",
    # orchestrator 经 runtime_facade 按名字取这些模块，没有静态导入，要手动列出
    "agents.test",
    "agents.deploy",
    "actions.diagnose_ticket",
    "actions.knowledge_distill",
    "actions.ue_editor_control",
    "query_engine",
    "query_engine.engine",
    "query_engine.events",
    "skills",
    "skills.loader",
    "hooks",
    "hooks.registry",
    "hooks.builtin",
    "mcp_client",
    "event_bus",
    "session_logger",
    "api",
    "api.tickets",
    "api.event_streams",
    "api.frontend_pages",
    "api.local_images",
    "api.system",
    "services.agent_tools_settings",
    "services.file_manager",
    "api.llm_config",
    "services.llm_config",
    "services.global_llm_config",
    "api.metrics",
    "services.metrics",
    "api.sop_config",
    "services.sop_config",
    "api.chat",
    "api.chat.blackboard",
    "services.chat.agent_reply",
    "services.chat.assistant_turn",
    "services.chat.pm_prompts",
    "services.chat.blackboard",
    "services.chat.blackboard_sections",
    "services.chat.blackboard_topics",
    "api.chat.cli_task_reads",
    "services.chat.cli_task_reads",
    "api.chat.project_history",
    "api.chat.session_creation",
    "api.chat.session_deletion",
    "api.chat.session_lists",
    "api.chat.session_messages",
    "api.chat.session_trace",
    "services.chat.session_creation",
    "services.chat.session_deletion",
    "services.chat.session_lists",
    "services.chat.message_fields",
    "services.chat.project_history",
    "repositories.projects",
    "repositories.requirements",
    "repositories.tickets",
    "repositories.ticket_logs",
    "repositories.ticket_state",
    "repositories.knowledge",
    "knowledge_documents",
    "knowledge_search",
    "services.chat.session_messages",
    "services.chat.session_trace",
    "api.projects",
    "api.project_preview",
    # pywebview 后端
    "webview",
    "webview.guilib",
    "pythonnet",
    "clr",
    # pystray
    "pystray",
    "PIL",
    "PIL.Image",
]

# Plugin discovery walks physical plugin directories, then imports action packages by name.
# Include their modules in the PYZ and their manifests, prompts and templates in the same layout.
for file in sorted((BACKEND / "plugins").rglob("*")):
    if not file.is_file() or any(part.startswith(".") or part == "__pycache__" for part in file.relative_to(BACKEND).parts):
        continue
    if file.suffix == ".py":
        module = file.relative_to(BACKEND).with_suffix("").as_posix().replace("/", ".")
        hiddenimports.append(module.removesuffix(".__init__"))
    elif file.suffix.lower() in {".json", ".yaml", ".yml", ".md", ".ts", ".html", ".png", ".wav"}:
        datas.append((str(file), file.parent.relative_to(BACKEND).as_posix()))

# ── 分析 ──────────────────────────────────────────────────────────────────────
a = Analysis(
    [str(ROOT / "desktop.py")],
    pathex=[str(ROOT), str(BACKEND)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # 排除不需要的大型包
        "tkinter", "matplotlib", "numpy", "pandas",
        "scipy", "IPython", "jupyter",
    ],
    module_collection_mode={"plugins": "pyz+py"},  # Discovery checks physical actions/ directories.
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

# PyInstaller compares the icon path when reusing an EXE, so change it when the bytes change.
icon_data = (ROOT / "frontend" / "assets" / "arda-logo.ico").read_bytes()
icon_path = Path(workpath) / f"arda-logo-{sha256(icon_data).hexdigest()[:16]}.ico"
icon_path.write_bytes(icon_data)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=PACKAGE_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,          # 无控制台窗口；排查启动问题时可临时改 True
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(icon_path),
)

coll = COLLECT(
    exe,
    a.binaries,
    # skills/ 和 sop/ 按目录收录；本机运行产生的字节码不是发行资源。
    [entry for entry in a.datas if not (
        Path(entry[0]).parts[0] in {"skills", "sop"} and
        ("__pycache__" in Path(entry[0]).parts or Path(entry[0]).suffix.lower() in {".pyc", ".pyo"})
    )],
    strip=False,
    upx=True,
    upx_exclude=[],
    name=PACKAGE_NAME,
)
