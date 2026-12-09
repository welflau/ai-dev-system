"""记忆的查看、导入导出和知识文档查询。"""
import database
import utils
from datetime import date
from pathlib import Path
import json as _j
import re
import subprocess
import sys
from typing import Optional

from services.commands import CommandResult
import logging
from repositories import projects as project_repo
from repositories import knowledge, memories

logger = logging.getLogger("api.commands")


async def _cmd_memory(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """查询 Agent 记忆"""
    query = args.strip()
    try:
        rows = await memories.visible(database.db, project_id or "__global__", query)
        if not rows:
            return CommandResult(success=True, output="暂无记忆记录" + (f"（查询：{query}）" if query else ""))
        lines = [f"共找到 {len(rows)} 条记忆：\n"]
        for r in rows:
            lines.append(f"**[{r['type']}]** {r['title']}")
            if r['content']:
                lines.append(f"  {r['content'][:100]}{'…' if len(r['content']) > 100 else ''}")
        return CommandResult(success=True, output="\n".join(lines), data={"memories": [dict(r) for r in rows]})
    except Exception as e:
        return CommandResult(success=False, output=f"查询记忆失败: {e}")


async def _cmd_memory_export(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """将项目记忆导出到 {仓库}/.ads/memory.md（P3）"""
    if not project_id:
        return CommandResult(success=False, output="❌ /memory-export 需要在项目内使用")
    try:
        # 查项目仓库路径
        row = await project_repo.named_repo(database.db, project_id)
        if not row or not row.get("git_repo_path"):
            return CommandResult(success=False, output="❌ 项目没有配置 Git 仓库路径")
        repo_path = Path(row["git_repo_path"])
        ads_dir = repo_path / ".ads"
        ads_dir.mkdir(exist_ok=True)

        # 查记忆
        rows = await memories.export_project(database.db, project_id)
        if not rows:
            return CommandResult(success=True, output="项目暂无记忆，无需导出")

        _ICONS = {"user_profile":"👤", "behavior_feedback":"💬",
                  "project_context":"📁", "external_ref":"🔗",
                  "user":"👤", "project":"📁", "technical":"📁",
                  "decision":"📁", "insight":"💬", "project_status":"📁", "handoff":"📁"}
        lines = [f"# 项目记忆（{row['name']}）\n\n> 最后导出：{utils.now_iso()[:10]}\n"]
        for r in rows:
            icon = _ICONS.get(r["type"], "📝")
            date = r["created_at"][:10]
            lines.append(f"- [{icon} {r['type']}] **{r['title']}**（{date}）")
            if r["content"]:
                lines.append(f"  {r['content'][:200]}")
        content = "\n".join(lines)
        (ads_dir / "memory.md").write_text(content, encoding="utf-8")
        return CommandResult(
            success=True,
            output=f"✅ 已导出 {len(rows)} 条记忆到 `.ads/memory.md`",
            data={"path": str(ads_dir / "memory.md"), "count": len(rows)},
        )
    except Exception as e:
        return CommandResult(success=False, output=f"导出失败: {e}")


async def _cmd_memory_import(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """从 {仓库}/.ads/memory.md 导入记忆到数据库（P3）"""
    if not project_id:
        return CommandResult(success=False, output="❌ /memory-import 需要在项目内使用")
    try:
        row = await project_repo.find_repo_location(database.db, project_id)
        if not row or not row.get("git_repo_path"):
            return CommandResult(success=False, output="❌ 项目没有配置 Git 仓库路径")
        memory_file = Path(row["git_repo_path"]) / ".ads" / "memory.md"
        if not memory_file.exists():
            return CommandResult(success=False, output="❌ 找不到 .ads/memory.md，请先在仓库中创建")
        content = memory_file.read_text(encoding="utf-8", errors="replace")

        # 简单解析：每行 "- [图标 type] **标题**（日期）" + 下一行内容
        pattern = re.compile(r"-\s+\[.+?\s+(\w+)\]\s+\*\*(.+?)\*\*")
        imported = 0
        lines = content.splitlines()
        i = 0
        while i < len(lines):
            m = pattern.match(lines[i].strip())
            if m:
                mem_type, title = m.group(1), m.group(2)
                memo_content = ""
                if i + 1 < len(lines) and lines[i+1].startswith("  "):
                    memo_content = lines[i+1].strip()
                    i += 1
                # 不重复导入（按 title 去重）
                exists = await memories.find_title(database.db, project_id, title)
                if not exists:
                    await memories.add_imported(database.db, {
                        "id": utils.generate_id("MEM"),
                        "project_id": project_id,
                        "type": mem_type if mem_type in ("user_profile","behavior_feedback","project_context","external_ref") else "project_context",
                        "agent_type": "import",
                        "title": title[:200],
                        "content": memo_content[:2000],
                        "tags": "[]",
                        "requirement_id": None,
                        "ticket_id": None,
                        "created_at": utils.now_iso(),
                    })
                    imported += 1
            i += 1
        return CommandResult(success=True, output=f"✅ 已导入 {imported} 条记忆（跳过重复项）")
    except Exception as e:
        return CommandResult(success=False, output=f"导入失败: {e}")


async def _cmd_save_to_knowledge(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """将对话内容归档为 .ads/wiki/ 知识条目"""
    if not project_id:
        return CommandResult(success=False, output="❌ /save-to-knowledge 需要在项目内使用")
    try:
        row = await project_repo.named_repo(database.db, project_id)
        if not row or not row.get("git_repo_path"):
            return CommandResult(success=False, output="❌ 项目没有配置 Git 仓库路径")
        repo = Path(row["git_repo_path"])
        wiki_dir = repo / ".ads" / "wiki"

        # 获取最近对话历史作为上下文
        history = context.get("history") or []
        recent = history[-6:] if len(history) > 6 else history
        history_text = "\n".join(
            f"{m.get('role','?')}: {str(m.get('content',''))[:300]}" for m in recent
        ) or "(无历史)"

        title_hint = args.strip() or "知识点"

        # LLM 生成 wiki 条目
        from llm_client import llm_client
        prompt = f"""你是技术文档助手。请根据下面的对话内容，生成一篇结构化的技术知识 wiki 条目。

标题提示：{title_hint}

对话内容：
{history_text}

请生成完整的 Markdown wiki 条目，包含 YAML frontmatter：

```markdown
---
title: "条目标题"
feature: <功能域，如：mass-npc / network-sync / rendering / ui / gameplay / misc>
role: [programmer]
type: <文档类型：technical-design / bugfix / howto / decision>
status: active
tags: [tag1, tag2]
summary: "一句话摘要（60字以内）"
---

# 标题

## 问题/背景
（描述问题或背景）

## 解决方案/结论
（核心知识点）

## 关键细节
（重要技术细节）
```

只输出 markdown 内容，不要额外解释。"""

        content = await llm_client.generate(prompt, max_tokens=2000, temperature=0.2)
        content = content.strip()

        # 从生成内容中提取 feature 字段确定保存路径
        feature_match = re.search(r'feature:\s*([^\n\r]+)', content)
        feature = feature_match.group(1).strip().strip('"\'') if feature_match else "misc"
        safe_feature = re.sub(r'[^\w\-]', '_', feature)

        # 生成文件名（从 title 字段）
        title_match = re.search(r'title:\s*"?([^"\n\r]+)"?', content)
        raw_title = title_match.group(1).strip() if title_match else title_hint
        safe_title = re.sub(r'[^\w\-一-鿿]', '_', raw_title)[:50]

        # 创建目录并写入
        feature_dir = wiki_dir / safe_feature
        feature_dir.mkdir(parents=True, exist_ok=True)
        filename = f"{date.today().strftime('%Y%m%d')}_{safe_title}.md"
        out_file = feature_dir / filename
        out_file.write_text(content, encoding="utf-8")

        # 重新生成 wiki_index
        try:
            script = Path(__file__).resolve().parents[2] / "scripts" / "gen_wiki_index.py"
            subprocess.run(
                [sys.executable, str(script), str(wiki_dir), "--budget", "600"],
                capture_output=True, timeout=10
            )
        except (OSError, subprocess.SubprocessError):
            pass

        return CommandResult(
            success=True,
            output=f"✅ 已保存到 `.ads/wiki/{safe_feature}/{filename}`\n\n{content[:500]}..."
        )
    except Exception as e:
        return CommandResult(success=False, output=f"保存失败: {e}")


async def _cmd_search_knowledge(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """搜索项目 wiki；无 wiki 或无命中时回退到 knowledge_fts 系统/项目知识库。"""
    if not project_id:
        return CommandResult(success=False, output="❌ /search-knowledge 需要在项目内使用")
    if not args.strip():
        return CommandResult(success=False, output="❌ 请提供搜索关键词：/search-knowledge <关键词>")
    try:

        # 解析过滤器（仅作用于 wiki）
        query = args
        feature_filter = ""
        type_filter = ""
        fm = re.search(r'feature:(\S+)', args)
        tm = re.search(r'type:(\S+)', args)
        if fm:
            feature_filter = fm.group(1)
            query = query.replace(fm.group(0), "").strip()
        if tm:
            type_filter = tm.group(1)
            query = query.replace(tm.group(0), "").strip()
        if not query:
            return CommandResult(success=False, output="❌ 请提供搜索关键词：/search-knowledge <关键词>")

        lines = []
        wiki_hits = 0

        # --- 1. 项目 wiki（.ads/wiki）---
        repo_path = await project_repo.get_repo_path(database.db, project_id, missing="")
        wiki_dir = Path(repo_path) / ".ads" / "wiki" if repo_path else None
        if wiki_dir and wiki_dir.exists():
            from scripts.gen_wiki_index import scan_wiki
            entries = scan_wiki(wiki_dir)
            if feature_filter:
                entries = [e for e in entries if feature_filter.lower() in e["feature"].lower()]
            if type_filter:
                entries = [e for e in entries if type_filter.lower() in e["type"].lower()]
            kw = query.lower()
            scored = []
            for e in entries:
                score = 0
                if kw in e["title"].lower():
                    score += 3
                if kw in (e.get("summary") or "").lower():
                    score += 2
                if any(kw in t.lower() for t in (e.get("tags") or [])):
                    score += 1
                if score > 0:
                    scored.append((score, e))
            scored.sort(key=lambda x: -x[0])
            top = scored[:5]
            wiki_hits = len(top)
            if top:
                lines.append(f"## 项目 Wiki（{wiki_hits}）\n")
                for _, e in top:
                    lines.append(f"**{e['title']}** [{e['type']}] feature={e['feature']}")
                    if e.get("summary"):
                        lines.append(f"> {e['summary']}")
                    lines.append("")

        # --- 2. FTS 系统/项目知识库 ---
        fts_lines = []
        fts_count = 0
        try:
            clean = query.replace('"', " ").strip()
            fts_q = f'"{clean}"' if re.search(r'[.\-+*():!]', clean) else clean
            rows = await knowledge.search_snippets(database.db, fts_q, project_id)
            fts_count = len(rows)
            for r in rows:
                fname = r["filename"] or ""
                if fname.startswith("sys_docs__"):
                    display = fname[len("sys_docs__"):]
                elif fname.startswith("sys_devnotes__"):
                    display = fname[len("sys_devnotes__"):]
                else:
                    display = fname
                if display.endswith(".md"):
                    display = display[:-3]
                cite = f"[{display}](ads-kb:{r['id']})"
                fts_lines.append(f"- {cite}")
                if r["snippet"]:
                    fts_lines.append(f"  > {r['snippet']}")
        except Exception as e:
            logger.debug("search-knowledge FTS 回退失败: %s", e)

        if fts_lines:
            lines.append(f"## 系统/项目知识库（FTS {fts_count}）\n")
            lines.extend(fts_lines)
            lines.append("")
            lines.append("点击上方链接可在主舞台打开文档。")

        if not lines:
            hint = ""
            if not (wiki_dir and wiki_dir.exists()):
                hint = " 项目尚未创建 wiki（可用 `/save-to-knowledge` 归档）。"
            return CommandResult(
                success=True,
                output=f"未找到匹配「{query}」的知识条目。{hint}".strip(),
            )

        header = f"搜索「{query}」"
        return CommandResult(success=True, output=header + "\n\n" + "\n".join(lines))
    except Exception as e:
        return CommandResult(success=False, output=f"搜索失败: {e}")
