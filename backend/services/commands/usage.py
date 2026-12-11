"""费用、当前模型和会话显示。"""
from repositories import health as health_repo
from repositories import agent_models as agent_models_repo
import config
import database
from pathlib import Path
import asyncio as _asyncio
import platform
import re
import shutil
import sys
from time_utils import utc_now
from typing import Optional

from services.commands import CommandResult
from llm.public_config import model_config
from repositories import projects as project_repo
from repositories import model_usage


async def _cmd_compact(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """手动触发历史压缩"""
    session_id = context.get("session_id", "default")
    # 通知前端触发 compact（前端持有历史，由前端调用 _compact_history_with_llm）
    return CommandResult(
        success=True,
        output="✅ 已触发对话历史压缩",
        sse_events=[{"type": "compact_triggered", "session_id": session_id}],
    )


async def _cmd_clear(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """清空当前对话历史"""
    session_id = context.get("session_id", "default")
    return CommandResult(
        success=True,
        output="✅ 对话历史已清空",
        sse_events=[{"type": "clear_history", "session_id": session_id}],
    )


async def _cmd_cost(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """查看 LLM 使用费用"""
    opt = (args or "").strip().lower()
    try:

        now = utc_now()
        today = now.strftime("%Y-%m-%d")
        month_start = now.strftime("%Y-%m-01")

        async def _query(since: str) -> float:
            row = await model_usage.since(database.db, since + "T00:00:00")
            return round((row["total"] if row else 0.0), 4)

        if opt == "--session":
            session_id = context.get("session_id", "")
            if not session_id:
                return CommandResult(success=True, output="当前 session 费用：$0.0000（无 session_id）")
            row = await model_usage.for_session(database.db, session_id)
            cost = round((row["total"] if row else 0.0), 4)
            return CommandResult(success=True, output=f"当前 session 费用：${cost:.4f}")

        elif opt == "--month":
            # 按天展示本月明细
            rows = await model_usage.daily(database.db, month_start + 'T00:00:00')
            month_total = await _query(month_start)
            lines = [f"本月费用：${month_total:.4f}\n"]
            for r in rows:
                lines.append(f"  {r['day']}  ${r['total']:.4f}  ({r['calls']} 次调用)")
            return CommandResult(success=True, output="\n".join(lines))

        else:
            # 默认：今日 + 本月 + 7天趋势
            cost_today = await _query(today)
            cost_month = await _query(month_start)
            # 7 天趋势
            rows = await model_usage.trend(database.db, today[:8] + str(int(today[8:]) - 6).zfill(2) + 'T00:00:00')
            lines = [
                f"**今日费用**：${cost_today:.4f}",
                f"**本月累计**：${cost_month:.4f}",
            ]
            if rows:
                lines.append("\n近 7 天：")
                for r in rows:
                    bar = "█" * min(int(r["total"] * 1000), 20)
                    lines.append(f"  {r['day']}  ${r['total']:.4f}  {bar}")
            lines.append("\n`/cost --session` 查当前 session  |  `/cost --month` 查本月明细")
            return CommandResult(success=True, output="\n".join(lines))
    except Exception as e:
        return CommandResult(success=False, output=f"费用查询失败: {e}")


async def _cmd_help(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """显示所有可用命令"""
    from config import settings as _cfg
    from llm_client import llm_client

    view = model_config(llm_client)
    # LLM 状态
    if view.api_format == "cli":
        llm_info = f"CLI 模式 · {view.cli_type} · {view.cli_model}"
    else:
        llm_info = f"API 模式 · {view.api_format} · {view.model}"

    lines = [
        "## 🛠️ 可用命令\n",
        f"> 当前 LLM：{llm_info}\n",
        "### 基础",
        "| 命令 | 说明 |",
        "|------|------|",
        "| `/help` | 显示此帮助 |",
        "| `/model [模型名]` | 查看或切换当前模型 |",
        "| `/status` | 查看 LLM 连接状态 |",
        "| `/clear` | 清空当前对话历史 |",
        "| `/compact` | 手动压缩对话历史 |",
        "| `/context` | 查看 token 使用情况 |",
        "| `/cost` | 查看今日 API 费用 |",
        "",
        "### 记忆",
        "| 命令 | 说明 |",
        "|------|------|",
        "| `/memory [查询]` | 查看或搜索 Agent 记忆 |",
        "| `/memory-export` | 导出记忆到文件 |",
        "| `/memory-import <路径>` | 从文件导入记忆 |",
        "",
        "### AI 思考",
        "| 命令 | 说明 |",
        "|------|------|",
        "| `/think on/off/adaptive` | 切换 Extended Thinking 模式 |",
        "",
        "### 项目 / Git",
        "| 命令 | 说明 |",
        "|------|------|",
        "| `/commit [消息]` | 提交当前变更 |",
        "| `/diff` | 查看未提交变更 |",
        "| `/review` | AI 代码审查 |",
        "",
        "### 知识库",
        "| 命令 | 说明 |",
        "|------|------|",
        "| `/search-knowledge <关键词>` | 搜索知识库 |",
        "| `/save-to-knowledge` | 保存当前对话到知识库 |",
        "",
        "### UE 专属",
        "| 命令 | 说明 |",
        "|------|------|",
        "| `/ue-run <代码>` | 在 UE Editor 执行 Python |",
        "| `/ue-bp-gen <描述>` | AI 生成 Blueprint |",
        "| `/ue-level <描述>` | AI 生成关卡布局 |",
        "",
        "### 系统",
        "| 命令 | 说明 |",
        "|------|------|",
        "| `/skills` | 查看已加载 Skills |",
        "| `/doctor` | 系统健康检查 |",
        "| `/config <键> [值]` | 读写会话配置 |",
        "| `/mcp` | 查看 MCP 服务器状态 |",
        "| `/init` | 初始化 ADS 目录结构 |",
        "| `/harness-audit` | Harness 健康审计 |",
    ]
    return CommandResult(success=True, output="\n".join(lines))


async def _cmd_status(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """显示 LLM 连接状态和系统信息"""
    from llm_client import llm_client

    view = model_config(llm_client)
    # LLM 状态
    if view.api_format == "cli":
        resolved = shutil.which(view.cli_cmd) or "未找到"
        llm_lines = [
            f"**LLM 接入方式：** CLI",
            f"**工具类型：** {view.cli_type}",
            f"**可执行文件：** `{view.cli_cmd}` → `{resolved}`",
            f"**当前模型：** `{view.cli_model}`",
            f"**无输出超时：** {view.cli_timeout}s",
        ]
    else:
        configured = "✅ 已配置" if llm_client.is_configured else "❌ 未配置"
        llm_lines = [
            f"**LLM 接入方式：** {view.api_format.upper()} API  {configured}",
            f"**Endpoint：** `{view.base_url or '未设置'}`",
            f"**当前模型：** `{view.model}`",
            f"**超时：** {view.timeout}s  **重试：** {view.max_retries}次",
        ]

    # 系统信息
    sys_lines = [
        f"**Python：** {sys.version.split()[0]}",
        f"**平台：** {platform.system()} {platform.release()}",
        f"**DB：** `{config.settings.DB_PATH}`",
    ]

    lines = ["## 📊 系统状态\n", "### LLM"] + llm_lines + ["", "### 系统"] + sys_lines
    return CommandResult(success=True, output="\n".join(lines))


async def _cmd_model(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """查看或切换当前模型"""
    from llm_client import (
        llm_client,
        get_cli_model_options,
        fetch_cli_models,
        get_agent_llm_config,
        _invalidate_agent_client,
        _CLI_MODEL_RUNTIME,
    )

    arg = args.strip()
    override = await get_agent_llm_config("ChatAssistant")
    view = model_config(llm_client)
    api_format = (override or {}).get("api_format") or view.api_format
    cli_type = (override or {}).get("cli_type") or view.cli_type
    cli_cmd = (override or {}).get("cli_cmd") or view.cli_cmd

    if not arg:
        # 查看当前模型并弹出模型选择卡片
        if api_format == "cli":
            if cli_type == "codebuddy" or cli_type not in _CLI_MODEL_RUNTIME:
                try:
                    await _asyncio.wait_for(fetch_cli_models(cli_type, cli_cmd or ""), timeout=5.0)
                except Exception:
                    pass
            available = get_cli_model_options().get(cli_type, [])
            override_cli_model = ((override or {}).get("cli_model") or "").strip()
            if cli_type == "agy":
                # agy 留空 = 用 CLI 默认模型；不能回退全局 cli_model（那是别的 CLI 的模型名）
                current_model = override_cli_model
            else:
                current_model = override_cli_model or view.cli_model or ""
            lines = [
                f"**当前模型：** `{current_model}`",
                f"**接入方式：** CLI · {cli_type}",
                "",
            ]
            if available:
                lines.append("**可用模型：**")
                for m in available:
                    marker = " ← 当前" if m == current_model else ""
                    lines.append(f"- `{m}`{marker}")
            lines.append("\n点击卡片中的模型直接切换，或输入 `/model <模型名>`")
            return CommandResult(
                success=True,
                output="\n".join(lines),
                data={
                    "type": "model_selector",
                    "api_format": "cli",
                    "cli_type": cli_type,
                    "cli_cmd": cli_cmd or "",
                    "current_model": current_model,
                    "models": available,
                },
            )
        else:
            current_model = ((override or {}).get("model") or view.model or "").strip()
            common_api_models = [
                "claude-sonnet-4-6",
                "claude-opus-4-8",
                "claude-haiku-4-5",
                "gpt-5.4",
                "gemini-3.1-pro",
                "deepseek-v4-pro-ioa",
            ]
            if current_model and current_model not in common_api_models:
                common_api_models.insert(0, current_model)
            lines = [
                f"**当前模型：** `{current_model}`",
                f"**接入方式：** API · {api_format}",
                "\n点击卡片中的模型直接切换，或输入 `/model <模型名>`",
            ]
            return CommandResult(
                success=True,
                output="\n".join(lines),
                data={
                    "type": "model_selector",
                    "api_format": api_format,
                    "cli_type": "",
                    "cli_cmd": "",
                    "current_model": current_model,
                    "models": common_api_models,
                },
            )

    # 切换模型
    if api_format == "cli":
        override_cli_model = ((override or {}).get("cli_model") or "").strip()
        if cli_type == "agy":
            old = override_cli_model or "agy 默认模型"
        else:
            old = override_cli_model or view.cli_model or ""
        if override is not None:
            # ChatAssistant 有独立覆盖：只改覆盖行；全局可能挂着别的 CLI，不能被写花
            try:
                await agent_models_repo.update_chat_cli_model(database.db, arg)
                _invalidate_agent_client("ChatAssistant")
            except Exception:
                pass
        else:
            llm_client.cli_model = arg
            config.settings.LLM_CLI_MODEL = arg
            # 持久化到 .env
            try:
                from config import BASE_DIR
                env_path = BASE_DIR / ".env"
                if env_path.exists():
                    text = env_path.read_text(encoding="utf-8")
                    if "LLM_CLI_MODEL=" in text:
                        text = re.sub(r"LLM_CLI_MODEL=.*", f"LLM_CLI_MODEL={arg}", text)
                    else:
                        text += f"\nLLM_CLI_MODEL={arg}\n"
                    env_path.write_text(text, encoding="utf-8")
            except Exception:
                pass
        return CommandResult(
            success=True,
            output=f"✅ 模型已切换：`{old}` → `{arg}`",
            data={"type": "model_switched", "old_model": old, "current_model": arg},
        )
    else:
        old = ((override or {}).get("model") or view.model or "").strip()
        if override is not None:
            # 同 CLI 分支：有覆盖时只改覆盖行，不动全局
            try:
                await agent_models_repo.update_chat_model(database.db, arg)
                _invalidate_agent_client("ChatAssistant")
            except Exception:
                pass
        else:
            llm_client.model = arg
            config.settings.LLM_MODEL = arg
            try:
                from config import BASE_DIR
                env_path = BASE_DIR / ".env"
                if env_path.exists():
                    text = env_path.read_text(encoding="utf-8")
                    if "LLM_MODEL=" in text:
                        text = re.sub(r"LLM_MODEL=.*", f"LLM_MODEL={arg}", text)
                    else:
                        text += f"\nLLM_MODEL={arg}\n"
                    env_path.write_text(text, encoding="utf-8")
            except Exception:
                pass
        return CommandResult(
            success=True,
            output=f"✅ 模型已切换：`{old}` → `{arg}`",
            data={"type": "model_switched", "old_model": old, "current_model": arg},
        )


async def _cmd_doctor(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """检查 ADS 运行环境健康状态"""
    lines = ["## ADS 环境诊断\n"]

    # 1. 数据库
    try:
        from database import db
        await health_repo.probe(db)
        lines.append("✅ 数据库：连接正常")
    except Exception as e:
        lines.append(f"❌ 数据库：{e}")

    # 2. LLM 连通性
    try:
        from llm_client import llm_client
        if llm_client.is_configured:
            lines.append(f"✅ LLM：已配置（{model_config(llm_client).model}）")
        else:
            lines.append("⚠️ LLM：未配置（缺少 LLM_BASE_URL / LLM_API_KEY）")
    except Exception as e:
        lines.append(f"❌ LLM：{e}")

    # 3. MCP servers
    try:
        from mcp_client import mcp_client
        status = mcp_client.get_status()
        servers = status.get("servers", {})
        if not servers:
            lines.append("⭕ MCP：无已配置 server")
        else:
            running = [n for n, s in servers.items() if s.get("status") == "running"]
            disabled = [n for n, s in servers.items() if not s.get("enabled")]
            failed = [n for n, s in servers.items() if s.get("enabled") and s.get("status") != "running"]
            lines.append(f"{'✅' if not failed else '⚠️'} MCP：{len(running)} 运行中 / {len(disabled)} 已禁用"
                        + (f" / {len(failed)} 启动失败（{', '.join(failed)}）" if failed else ""))
    except Exception as e:
        lines.append(f"❌ MCP：{e}")

    # 4. 项目 Git 仓库（若在项目内）
    if project_id:
        try:
            from database import db
            row = await project_repo.named_repo(db, project_id)
            if row and row.get("git_repo_path"):
                repo = Path(row["git_repo_path"])
                if repo.exists():
                    has_git = (repo / ".git").exists()
                    has_ads = (repo / ".ads").exists()
                    has_claude = (repo / ".claude").exists()
                    lines.append(f"✅ 项目仓库：`{repo}`")
                    lines.append(f"   git: {'✅' if has_git else '❌'}  .ads/: {'✅' if has_ads else '⭕'}  .claude/: {'✅' if has_claude else '⭕'}")
                else:
                    lines.append(f"❌ 项目仓库路径不存在：`{row['git_repo_path']}`")
            else:
                lines.append("⭕ 项目仓库：未配置 git_repo_path")
        except Exception as e:
            lines.append(f"❌ 项目仓库检查：{e}")

    # 5. 今日费用
    try:
        from database import db
        today = utc_now().strftime("%Y-%m-%d")
        row = await model_usage.since(db, today + 'T00:00:00')
        cost = round((row["total"] if row else 0.0), 4)
        lines.append(f"💰 今日费用：${cost:.4f}")
    except Exception:
        pass

    return CommandResult(success=True, output="\n".join(lines))
