"""H5 / Phaser 套件的产品验收证据提供器（Acceptance Provider）。

解决核心痛点：
1. 公共 `AcceptanceReviewAction` 在 CLI 模式下只把截图路径 `docs/.../acceptance_xxx.png`
   写进 prompt，而 CLI 纯生成运行在隔离目录（无工具），LLM 读不到图片文件，只能报错：
   「无法完成验收：指定的验收截图在工作目录中不存在，工作目录内也无任何代码或截图文件可供回退判断」。
2. H5 Canvas 游戏在静态单帧截图下无法仅凭图片文件名判断「地面、多平台、边界、碰撞、文字对比度」，
   必须由 H5 插件把：
   - 刚刚跑过的 `h5_typecheck` + `h5_playtest` 真实客观报告（`canvas_found`、`canvas_size`、
     `errors=0`、`contrast_issues`、构建产物）
   - 关键源码实现证据（如 `src/scenes/GameScene.ts`、`src/level/levelBuilder.ts` 等核心片段）
   - 針對 Phaser Canvas 游戏的专属验收准则
   直接打包注入给 `AcceptanceReviewAction`，让产品验收既有客观运行证据、又有代码实现证据。
"""
from __future__ import annotations

import database
import git_manager
import json
import logging
from pathlib import Path
from typing import Any, Dict, List
from actions.candidate_tree import candidate_path

logger = logging.getLogger("plugins.h5.acceptance")


def _prioritize_source(dev_result, code_map):
    # 优先挑选本次修改的文件 + src/ 下的核心业务代码
    dev_files = []
    if isinstance(dev_result, dict) and isinstance(dev_result.get("files"), dict):
        dev_files = [
            k for k in dev_result["files"].keys()
            if not k.startswith("docs/")
        ]

    priority_files: List[str] = []
    for f in dev_files:
        if f in code_map and f not in priority_files:
            priority_files.append(f)
    for f in sorted(code_map.keys()):
        if f.startswith("src/") and f not in priority_files:
            priority_files.append(f)
    for f in sorted(code_map.keys()):
        if not f.startswith("docs/") and f not in priority_files:
            priority_files.append(f)
    return priority_files


async def _ticket_sources(store, project_id, ticket_id, root):
    """Review current files written across this ticket, including earlier development passes."""
    rows = await store.fetch_all(
        "SELECT command FROM ticket_commands WHERE project_id=? AND ticket_id=? "
        "AND agent_type='DevAgent' AND command_type='write_file' AND status='success' "
        "ORDER BY created_at DESC LIMIT 400", (project_id, ticket_id))
    sources = {}
    for row in rows:
        command = row["command"]
        if not command.startswith("写入文件: "):
            continue
        try:
            rel = candidate_path(command.removeprefix("写入文件: "))
        except ValueError:
            continue
        file = root / rel
        if (rel in sources or any(p.startswith(".") or p in {"node_modules","dist","build","docs"} for p in Path(rel).parts)
                or file.suffix.lower() not in {".html",".css",".ts",".tsx",".js",".jsx",".mjs",".json"}
                or file.resolve() != file or not file.is_file() or file.stat().st_size > 256_000):
            continue
        sources[rel] = file.read_text(encoding="utf-8", errors="replace")
        if len(sources) == 40:
            break
    return sources


async def build_acceptance_evidence(context: Dict[str, Any]) -> Dict[str, Any]:
    """为 H5 / Phaser 项目构建插件级产品验收证据包。

    返回字段：
      - evidence_markdown: 直接拼入验收 prompt 的客观运行证据与关键代码摘要
      - extra_check_items: H5 游戏专属验收检查项
      - acceptance_rules: 覆盖/补充给 ProductAgent 的验收判定准则
    """
    ticket_id = str(context.get("ticket_id") or "")
    project_id = str(context.get("project_id") or "")
    existing_code: Dict[str, str] = context.get("existing_code") or {}
    dev_result: Dict[str, Any] = context.get("dev_result") or {}

    sections: List[str] = []

    # 1. 从数据库捞取最近一次 h5_typecheck 与 h5_playtest 的真实通过记录
    playtest_detail: Dict[str, Any] = {}
    typecheck_detail: Dict[str, Any] = {}
    if ticket_id:
        try:
            rows = await database.db.fetch_all(
                """SELECT to_status, detail FROM ticket_logs
                   WHERE ticket_id = ? AND action IN ('complete', 'unblock')
                   ORDER BY created_at DESC, rowid DESC LIMIT 80""", (ticket_id,))
            for row in rows:
                status = row.get("to_status")
                if status in {"development_done", "architecture_done", "pending"}:
                    break  # previous generation is not evidence for this delivery
                det = row.get("detail") or {}
                if isinstance(det, str):
                    det = json.loads(det)
                if status == "h5_playtest_passed" and not playtest_detail:
                    playtest_detail = det
                if status == "h5_typecheck_passed" and not typecheck_detail:
                    typecheck_detail = det
        except Exception as e:
            logger.debug("读取 H5 阶段日志异常（忽略）: %s", e)

    sections.append("## 🎮 H5 / Phaser 插件自动化验收证据（真实运行报告）")
    if typecheck_detail:
        check = ("JavaScript 语法检查" if typecheck_detail.get("validation") == "javascript_syntax"
                 else "H5 静态检查")
        sections.append(f"- {check}：工单记录为通过。")
    else:
        sections.append("- 静态检查：未取得本轮通过记录。")
    if playtest_detail and not playtest_detail.get("runtime_skipped"):
        sections.append(f"- 浏览器入口运行检查：工单记录为通过。Canvas：{playtest_detail.get('has_canvas', '未记录')}。")
        for shot in playtest_detail.get("screenshots") or []:
            sections.append(f"- 运行截图：`{shot}`")
    else:
        sections.append("- 浏览器运行：没有本轮实际试玩通过记录。")

    # 2. 提取关键源码片段（若 existing_code 没带，直接从仓库硬盘读取）
    code_map: Dict[str, str] = dict(existing_code)
    owned = {}
    if project_id and ticket_id:
        try:
            root = Path(git_manager.git_manager._repo_path(project_id)).resolve()
            owned = await _ticket_sources(database.db, project_id, ticket_id, root)
            code_map.update(owned)
            if owned:
                sections.append("本工单历次开发写入、当前仍存在的源码和配置（最后一次修复的文件只是其中一部分）：\n"
                                + "、".join(f"`{p}`" for p in owned))
            checks = await database.db.fetch_all(
                "SELECT tool, status, output FROM ticket_command_log WHERE project_id=? AND ticket_id=? "
                "AND source='delivery_verification' AND created_at>=COALESCE((SELECT MAX(created_at) "
                "FROM ticket_commands WHERE project_id=? AND ticket_id=? AND agent_type='DevAgent' "
                "AND command_type='write_file' AND status='success'),'') ORDER BY created_at DESC LIMIT 6",
                (project_id,ticket_id,project_id,ticket_id))
            for check in checks:
                sections.append(f"本轮独立实测 {check['tool']} ({check['status']})：\n{(check['output'] or '')[-1000:]}")
        except Exception as exc:
            logger.debug("无法载入工单历次开发或实测记录: %s", exc)
    if not code_map and project_id:
        try:
            repo_dir = Path(git_manager.git_manager._repo_path(project_id))
            if repo_dir.is_dir():
                for p in sorted(repo_dir.rglob("*.ts")):
                    rel = p.relative_to(repo_dir).as_posix()
                    if rel.startswith(("node_modules/", "dist/", "build/")):
                        continue
                    try:
                        code_map[rel] = p.read_text(encoding="utf-8", errors="replace")
                    except (OSError, UnicodeError):
                        pass
        except Exception as e:
            logger.debug("读取 H5 仓库源码异常（忽略）: %s", e)

    priority_files = list(dict.fromkeys([*owned, *_prioritize_source(dev_result, code_map)]))

    if priority_files:
        sections.append("\n## 📄 核心代码实现摘要（供核对需求功能点）")
        budget = 6500
        used = 0
        for rel_path in priority_files[:8]:
            content = (code_map.get(rel_path) or "").strip()
            if not content:
                continue
            snippet = content[:1500]
            if len(content) > 1500:
                snippet += "\n// ... (其余代码省略)"
            block = f"### `{rel_path}`\n```typescript\n{snippet}\n```"
            if used + len(block) > budget and used > 0:
                break
            sections.append(block)
            used += len(block)

    return {
        "evidence_markdown": "\n\n".join(sections),
        "extra_check_items": [
            "项目实际需要的构建或静态检查是否通过",
            "入口能否在目标运行环境打开并响应输入",
            "交付源码和可重复测试是否覆盖需求中的核心行为",
        ],
        "acceptance_rules": (
            "严禁因为无法直接用工具读取本地截图文件而判 0 分。请使用上方记录、源码和测试逐项验收。"
            "没有证据的项目标为未验证；页面加载或存在画布只能证明入口运行，不能据此判断玩法、另一平台或真机已通过。"
        ),
    }
