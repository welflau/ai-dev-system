"""项目工作区、审查和扩展配置。"""
import database
from datetime import date
from pathlib import Path
from pathlib import Path as _P
import json as _j
import re
import subprocess
from typing import Optional

from services.commands import CommandResult
from repositories import projects as project_repo
from runtime_facade import review_staged_changes, skill_audit_report


_MCP_TEMPLATE = """{
  "_comment": "项目级 MCP 配置。与 backend/mcp_servers.json 合并，项目层优先。",
  "_usage": {
    "enable_global_server": "将全局层 enabled:false 的 server 在本项目启用",
    "disable_global_server": "将全局层 enabled:true 的 server 在本项目禁用",
    "add_private_server": "添加仅本项目可用的私有 MCP server"
  },
  "_example_enable_filesystem": {
    "type": "stdio",
    "command": "npx",
    "args": ["-y", "@modelcontextprotocol/server-filesystem", "."],
    "enabled": true,
    "_note": "去掉此条目的 _ 前缀即可激活"
  }
}
"""


async def _cmd_ads_init(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """初始化项目 .ads/ 目录结构，根据 traits 生成对应规则模板"""
    if not project_id:
        return CommandResult(success=False, output="❌ /ads-init 需要在项目内使用")
    force = "--force" in (args or "")
    try:
        row = await project_repo.workspace_config(database.db, project_id)
        if not row or not row.get("git_repo_path"):
            return CommandResult(success=False, output="❌ 项目没有配置 Git 仓库路径")
        repo = Path(row["git_repo_path"])
        ads_dir = repo / ".ads"

        # 创建目录结构
        (ads_dir / "rules").mkdir(parents=True, exist_ok=True)
        (ads_dir / "rules" / "workflow").mkdir(parents=True, exist_ok=True)
        (ads_dir / "skills").mkdir(parents=True, exist_ok=True)

        traits: list = _j.loads(row.get("traits") or "[]")
        traits_set = set(t.lower() for t in traits)
        created: list[str] = []

        def _write(rel: str, content: str) -> None:
            p = ads_dir / rel
            if not p.exists() or force:
                p.write_text(content, encoding="utf-8")
                created.append(rel)

        # config.json
        _write("config.json", _j.dumps({
            "project_name": row["name"],
            "traits": traits,
            "description": "",
            "aicr": {"autoaicr": True, "precommit": False}
        }, ensure_ascii=False, indent=2))

        # rules/project-rules.md — 常驻，无 paths
        _write("rules/project-rules.md",
            "---\nalwaysApply: true\npriority: medium\ndescription: 项目编码规范\n---\n\n"
            "# 项目规范\n\n<!-- 在这里写项目专属的编码约定 -->\n")

        # C++ 规则（ue5 / unreal / cpp 项目）
        if traits_set & {"ue5", "unreal", "ue", "cpp", "game-ue"}:
            _write("rules/cpp-rules.md",
                '---\nalwaysApply: false\npaths:\n  - "**/*.cpp"\n  - "**/*.h"\n  - "**/*.hpp"\n'
                'priority: high\ndescription: 项目 C++ 专属规范\n---\n\n'
                "# 项目 C++ 规范\n\n<!-- 在这里补充项目特有的 C++ 约定 -->\n")

        # TypeScript 规则
        if traits_set & {"typescript", "ts", "react", "frontend", "ui"}:
            _write("rules/ts-rules.md",
                '---\nalwaysApply: false\npaths:\n  - "**/*.ts"\n  - "**/*.tsx"\n'
                'priority: high\ndescription: 项目 TypeScript 专属规范\n---\n\n'
                "# 项目 TypeScript 规范\n\n<!-- 在这里补充项目特有的 TS 约定 -->\n")

        # Python 规则
        if traits_set & {"python", "py", "backend", "ml"}:
            _write("rules/python-rules.md",
                '---\nalwaysApply: false\npaths:\n  - "**/*.py"\n'
                'priority: high\ndescription: 项目 Python 专属规范\n---\n\n'
                "# 项目 Python 规范\n\n<!-- 在这里补充项目特有的 Python 约定 -->\n")

        # workflow/autoaicr.md — AutoAICR 场景补充
        _write("rules/workflow/autoaicr.md",
            "---\nalwaysApply: false\nscene: autoaicr\npriority: medium\n"
            "description: 项目级 AutoAICR 补充规则\n---\n\n"
            "# 项目 AutoAICR 补充\n\n<!-- 在这里写项目特有的编辑后自检规则 -->\n")

        # mcp_servers.json — 项目级 MCP 配置模板
        _write("mcp_servers.json", _MCP_TEMPLATE)

        # ── ClaudeCompat Phase E：检测 .claude/ 已存在 ──────────────────
        claude_dir = repo / ".claude"
        has_claude = claude_dir.exists()
        claude_mode = "--claude" in (args or "")

        if has_claude and not claude_mode:
            # 扩展模式：.claude/ 已有，只生成 ADS 专属文件，不重复创建规则
            ext_note = (
                "\n\n📌 **扩展模式**：检测到 `.claude/` 已存在。\n"
                "ADS 将自动读取 `.claude/rules/`、`CLAUDE.md` 和 `.claude/commands/`。\n"
                "`.ads/` 作为扩展层，仅需填写 ADS 专属配置（mcp_servers.json / wiki / config.json）。\n"
                "如需覆盖 `.claude/rules/` 中的规则，在 `.ads/rules/` 创建同名文件即可。"
            )
        elif claude_mode:
            # --claude 模式：同时生成标准 .claude/ 骨架
            claude_created = []
            def _write_claude(rel: str, content: str) -> None:
                p = claude_dir / rel
                if not p.exists() or force:
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text(content, encoding="utf-8")
                    claude_created.append(f".claude/{rel}")

            _write_claude("settings.json", _j.dumps({"permissions": {"allow": [], "deny": []}}, indent=2))
            _write_claude("rules/.gitkeep", "")
            _write_claude("commands/.gitkeep", "")
            # 生成 CLAUDE.md 模板
            claude_md = repo / "CLAUDE.md"
            if not claude_md.exists() or force:
                claude_md.write_text(
                    "# 项目 AI 工作规范\n\n"
                    "<!-- 此文件同时被 Claude Code CLI 和 ADS 读取 -->\n\n"
                    "## 编码约定\n<!-- 在这里写项目编码规范 -->\n\n"
                    "## 禁止事项\n<!-- 在这里写 AI 禁止行为 -->\n",
                    encoding="utf-8"
                )
                claude_created.append("CLAUDE.md")
            created.extend(claude_created)
            ext_note = f"\n\n📁 已生成 `.claude/` 骨架（{len(claude_created)} 个文件）和 `CLAUDE.md`。"
        else:
            ext_note = ""

        # ADS.md 模板（如不存在）
        ads_md = repo / "ADS.md"
        if not ads_md.exists() or force:
            ads_md.write_text(
                "# ADS 项目指令\n\n"
                "<!-- 此文件仅被 ADS 读取，优先级高于 CLAUDE.md -->\n\n"
                "## Agent 行为约定\n<!-- 在这里写 ADS 专属指令 -->\n",
                encoding="utf-8"
            )
            created.append("ADS.md")

        summary = "\n".join(f"  ✅ {f}" for f in created) if created else "  （所有文件已存在，使用 --force 强制覆盖）"

        # .gitignore 检查
        gitignore_warn = ""
        gi_file = repo / ".gitignore"
        if gi_file.exists():
            gi_lines = gi_file.read_text(encoding="utf-8", errors="replace").splitlines()
            if any(l.strip() in (".*", "/.*") for l in gi_lines):
                gitignore_warn = (
                    "\n\n⚠️ 检测到 `.gitignore` 含 `.*` 规则，可能忽略 `.ads/`。\n"
                    "建议追加：\n```\n!.ads/\n!.ads/**\n```"
                )

        traits_info = f"（traits: {', '.join(traits) or '未设置'}）"
        return CommandResult(
            success=True,
            output=f"✅ `.ads/` 目录已初始化 {traits_info}\n{summary}\n\n"
                   f"目录：`{ads_dir}`\n\n"
                   f"编辑 `.ads/rules/` 下的规则文件写入项目约定，Agent 会自动按文件类型按需注入。"
                   f"{ext_note}{gitignore_warn}",
        )
    except Exception as e:
        return CommandResult(success=False, output=f"初始化失败: {e}")


async def _cmd_diff(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """查看项目 git diff"""
    if not project_id:
        return CommandResult(success=False, output="❌ /diff 需要在项目内使用")
    try:
        repo = await project_repo.get_repo_path(database.db, project_id, missing="")
        if not repo or not Path(repo).exists():
            return CommandResult(success=False, output="❌ 项目仓库路径无效")

        opt = (args or "").strip()
        staged = "--staged" in opt
        file_path = opt.replace("--staged", "").strip()

        cmd = ["git", "diff"]
        if staged:
            cmd.append("--staged")
        if file_path:
            cmd += ["--", file_path]

        proc = subprocess.run(cmd, cwd=repo, capture_output=True, text=True, timeout=15)
        diff_text = proc.stdout.strip()

        if not diff_text:
            label = "staged " if staged else ""
            return CommandResult(success=True, output=f"无{label}变更。")

        # 限制输出长度
        lines = diff_text.splitlines()
        truncated = len(lines) > 200
        output_lines = lines[:200]
        result = "\n".join(output_lines)
        if truncated:
            result += f"\n\n（已截断，共 {len(lines)} 行。使用 `/diff --staged <文件>` 查看单文件）"
        label = "Staged diff" if staged else "Working tree diff"
        return CommandResult(success=True, output=f"**{label}**\n```diff\n{result}\n```")
    except Exception as e:
        return CommandResult(success=False, output=f"git diff 失败: {e}")


async def _cmd_commit(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """AI 辅助生成 commit message 并提交"""
    if not project_id:
        return CommandResult(success=False, output="❌ /commit 需要在项目内使用")
    try:
        repo = await project_repo.get_repo_path(database.db, project_id, missing="")
        if not repo or not Path(repo).exists():
            return CommandResult(success=False, output="❌ 项目仓库路径无效")

        manual_msg = (args or "").strip()

        # 获取 staged diff
        proc = subprocess.run(["git", "diff", "--staged", "--stat"],
                              cwd=repo, capture_output=True, text=True, timeout=15)
        stat = proc.stdout.strip()
        if not stat:
            return CommandResult(success=True, output="⭕ 没有 staged 变更。请先 `git add` 要提交的文件。")

        if manual_msg:
            # 直接用指定消息提交
            commit_msg = manual_msg
        else:
            # LLM 生成 commit message
            diff_proc = subprocess.run(["git", "diff", "--staged"],
                                       cwd=repo, capture_output=True, text=True, timeout=15)
            diff_text = diff_proc.stdout[:6000]
            from llm_client import llm_client
            prompt = f"""请根据以下 git staged diff 生成一条简洁的 commit message。

规范：
- 第一行：英文，≤70 字符，格式 `<type>(<scope>): <subject>`
  type: feat/fix/refactor/docs/test/chore/perf
- 第二行：空行（如有正文）
- 正文：可用中文，说明原因和影响

只输出 commit message 文本，不要其他解释。

变更统计：
{stat}

Diff：
```diff
{diff_text}
```"""
            commit_msg = (await llm_client.generate(prompt, max_tokens=200, temperature=0.2)).strip()

        # 执行提交
        proc = subprocess.run(["git", "commit", "-m", commit_msg],
                              cwd=repo, capture_output=True, text=True, timeout=30)
        if proc.returncode == 0:
            output = proc.stdout.strip()
            return CommandResult(
                success=True,
                output=f"✅ 提交成功\n\n**Message**：\n```\n{commit_msg}\n```\n\n{output}"
            )
        else:
            return CommandResult(success=False, output=f"❌ 提交失败：\n{proc.stderr.strip()}")
    except Exception as e:
        return CommandResult(success=False, output=f"commit 失败: {e}")


async def _cmd_aicr_check(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """对 git staged diff 执行 PreCommit 审查"""
    if not project_id:
        return CommandResult(success=False, output="❌ /aicr-check 需要在项目内使用")
    try:
        row = await project_repo.repo_and_traits(database.db, project_id)
        if not row or not row.get("git_repo_path"):
            return CommandResult(success=False, output="❌ 项目没有配置 Git 仓库路径")
        repo = row["git_repo_path"]
        proc = subprocess.run(
            ["git", "diff", "--staged"],
            cwd=repo, capture_output=True, text=True, timeout=30
        )
        staged_diff = proc.stdout.strip()
        if not staged_diff:
            return CommandResult(success=True, output="✅ 没有 staged 变更，无需审查。")
        traits = _j.loads(row.get("traits") or "[]")
        result = await review_staged_changes(
            staged_diff=staged_diff,
            project_traits=traits,
            project_id=project_id,
        )
        md = result.to_markdown()
        if not md:
            return CommandResult(success=True, output="✅ PreCommit 扫描通过，未发现问题。")
        status = "✅ 通过" if result.passed else "❌ 发现阻断项"
        return CommandResult(success=True, output=f"{status}\n\n{md}")
    except Exception as e:
        return CommandResult(success=False, output=f"审查失败: {e}")


async def _cmd_harness_audit(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """生成 Harness 健康审计报告"""
    dm = re.search(r'--days\s+(\d+)', args or "")
    days = int(dm.group(1)) if dm else 7
    try:
        report = await skill_audit_report(project_id=project_id, days=days)

        # 可选：写入 audits/ 目录存档
        audits_dir = Path(__file__).resolve().parents[2] / "audits"
        audits_dir.mkdir(exist_ok=True)
        report_file = audits_dir / f"harness-{date.today()}.md"
        report_file.write_text(report, encoding="utf-8")

        return CommandResult(
            success=True,
            output=f"{report}\n\n---\n报告已存档：`{report_file}`"
        )
    except Exception as e:
        return CommandResult(success=False, output=f"审计失败: {e}")


async def _cmd_mcp_config(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """查看或修改项目级 MCP 配置"""
    if not project_id:
        return CommandResult(success=False, output="❌ /mcp-config 需要在项目内使用")

    try:

        repo_path = await project_repo.get_repo_path(database.db, project_id, missing="")
        if not repo_path:
            return CommandResult(success=False, output="❌ 项目没有配置 Git 仓库路径")

        repo = _P(repo_path)
        ads_mcp_file = repo / ".ads" / "mcp_servers.json"
        parts = (args or "").strip().split()
        op = parts[0].lower() if parts else "list"

        from mcp_client import mcp_client, _load_project_mcp_config, _merge_mcp_configs

        # ---- list（默认）----
        if op in ("list", ""):
            from mcp_client import sniff_project_http_mcp_servers
            try:
                await sniff_project_http_mcp_servers(repo_path, timeout=0.5)
            except Exception:
                pass
            merged = mcp_client.get_merged_config_for_project(repo_path)
            sources = mcp_client.get_project_config_source(repo_path)
            status_map = {n: s.status for n, s in mcp_client._servers.items()}

            lines = ["**当前项目 MCP Server 列表**（全局层 + 项目层 + 自动嗅探合并）\n"]
            lines.append(f"{'Server':<20} {'来源':<10} {'状态':<12} {'说明'}")
            lines.append("-" * 68)
            for name, cfg in sorted(merged.items()):
                src = sources.get(name, "global")
                enabled = cfg.get("enabled", False)
                svc_status = status_map.get(name, "disabled" if not enabled else "not_started")
                status_icon = "✅ 运行中" if svc_status == "running" else ("⭕ 已禁用" if not enabled else "⚠ 未启动")
                desc = cfg.get("description", "")[:35]
                src_tag = "🛰️自动嗅探" if src == "sniffed" else ("项目层" if src in ("project", "ads", "cursor", "claude", "codebuddy", "workbuddy") else ("全局层" if src == "global" else src))
                lines.append(f"{name:<20} {src_tag:<10} {status_icon:<12} {desc}")

            project_cfg = _load_project_mcp_config(repo_path)
            if not project_cfg:
                lines.append(f"\n项目层配置文件不存在（`.ads/mcp_servers.json`）。执行 `/ads-init` 创建模板。")
            return CommandResult(success=True, output="\n".join(lines))

        # ---- enable <name> ----
        if op == "enable":
            name = parts[1] if len(parts) > 1 else ""
            if not name:
                return CommandResult(success=False, output="用法：/mcp-config enable <server名>")
            proj_cfg = _load_project_mcp_config(repo_path)
            proj_cfg[name] = {**proj_cfg.get(name, {}), "enabled": True}
            ads_mcp_file.parent.mkdir(parents=True, exist_ok=True)
            ads_mcp_file.write_text(_j.dumps(proj_cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            return CommandResult(success=True, output=f"✅ `{name}` 已在项目层启用（写入 `.ads/mcp_servers.json`）\n重启服务后生效。")

        # ---- disable <name> ----
        if op == "disable":
            name = parts[1] if len(parts) > 1 else ""
            if not name:
                return CommandResult(success=False, output="用法：/mcp-config disable <server名>")
            proj_cfg = _load_project_mcp_config(repo_path)
            proj_cfg[name] = {**proj_cfg.get(name, {}), "enabled": False}
            ads_mcp_file.parent.mkdir(parents=True, exist_ok=True)
            ads_mcp_file.write_text(_j.dumps(proj_cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            return CommandResult(success=True, output=f"⭕ `{name}` 已在项目层禁用（写入 `.ads/mcp_servers.json`）")

        # ---- add <name> <command> [args...] ----
        if op == "add":
            if len(parts) < 3:
                return CommandResult(success=False, output="用法：/mcp-config add <名称> <命令> [参数...]")
            name = parts[1]
            cmd = parts[2]
            cmd_args = parts[3:] if len(parts) > 3 else []
            proj_cfg = _load_project_mcp_config(repo_path)
            if name in proj_cfg:
                return CommandResult(success=False, output=f"❌ `{name}` 已存在于项目层配置中")
            proj_cfg[name] = {
                "type": "stdio",
                "command": cmd,
                "args": cmd_args,
                "enabled": True,
                "description": f"项目私有 MCP server（通过 /mcp-config add 添加）",
            }
            ads_mcp_file.parent.mkdir(parents=True, exist_ok=True)
            ads_mcp_file.write_text(_j.dumps(proj_cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            return CommandResult(
                success=True,
                output=f"✅ 已添加项目私有 MCP server `{name}`\n命令：`{cmd} {' '.join(cmd_args)}`\n重启服务后生效。"
            )

        return CommandResult(success=False, output=f"❌ 未知操作：{op}。可选：list / enable / disable / add")
    except Exception as e:
        return CommandResult(success=False, output=f"MCP 配置操作失败: {e}")
