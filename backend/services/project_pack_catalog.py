"""Read a configuration pack’s contents and record project installation."""
import asyncio
import json
import re
from pathlib import Path

from fastapi import HTTPException
from repositories import pack_records


def describe(pack_dir, pack_name):
    meta = json.loads((pack_dir / "pack.json").read_text(encoding="utf-8"))

    CATEGORY_MAP = {
        "agents": "agents",
        "commands": "commands",
        "skills": "skills",
        "mcps": "mcps",
        "hooks": "hooks",
        "rules": "rules",
        "scripts": "scripts",
    }

    categories: dict = {k: [] for k in CATEGORY_MAP}

    def _extract_frontmatter(content: str) -> dict:
        if not content.startswith("---"):
            return {}
        end = content.find("\n---", 3)
        if end == -1:
            return {}
        fm_text = content[3:end].strip()
        result = {}
        for line in fm_text.splitlines():
            m = re.match(r'^(\w+)\s*:\s*(.+)$', line.strip())
            if m:
                result[m.group(1)] = m.group(2).strip().strip('"\'')
        return result

    for src_root_name in ("shared", "claude", "codebuddy"):
        src_root = pack_dir / src_root_name
        if not src_root.exists():
            continue
        scope = "" if src_root_name == "shared" else src_root_name

        for src_file in sorted(src_root.rglob("*")):
            if src_file.is_dir():
                continue
            rel = src_file.relative_to(src_root)
            parts = rel.parts

            if src_root_name == "shared" and src_file.name == "rules.md" and len(parts) == 1:
                try:
                    content = src_file.read_text(encoding="utf-8")
                    categories["rules"].append({
                        "name": f"{pack_name} rules",
                        "file": "rules.md",
                        "scope": "shared",
                        "description": "",
                        "emoji": "",
                        "color": "",
                        "content": content,
                    })
                except (OSError, UnicodeError):
                    pass
                continue

            if len(parts) < 2:
                continue
            cat_key = parts[0]
            if cat_key not in CATEGORY_MAP:
                continue

            try:
                content = src_file.read_text(encoding="utf-8")
            except Exception:
                content = ""

            fm = _extract_frontmatter(content) if src_file.suffix == ".md" else {}
            categories[cat_key].append({
                "name": fm.get("name") or src_file.stem.replace("-", " ").replace("_", " ").title(),
                "file": str(rel).replace("\\", "/"),
                "path": str(src_file).replace("\\", "/"),
                "scope": scope or "shared",
                "description": fm.get("description", ""),
                "emoji": fm.get("emoji", ""),
                "color": fm.get("color", ""),
                "preview": content[:200],
                "content": content,
            })

    return {
        "pack_name": pack_name,
        "meta": meta,
        "categories": {k: v for k, v in categories.items() if v},
    }


async def install(db, project_id, proj, repo_path, pack_name, manager, publish):
    ctx = {
        "project_name": proj.get("name", ""),
        "repo_path": repo_path,
        "tech_stack": proj.get("tech_stack", ""),
        "git_remote": proj.get("git_remote_url", ""),
    }

    async def _push_log(message: str, level: str = "info"):
        event = await pack_records.append_activity(db, project_id, "install_pack", message, level)
        await publish(project_id, "log_added", event)

    # 读取 pack 元信息用于日志
    _pack_meta: dict = {}
    try:
        _pack_meta = json.loads((manager.root / pack_name / "pack.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    _version = _pack_meta.get("version", "")
    _declared_targets = _pack_meta.get("targets", [])

    await _push_log(
        f"▶ 开始安装 ConfigPack: {pack_name}"
        + (f" v{_version}" if _version else "")
        + (f"  [声明目标: {', '.join(_declared_targets)}]" if _declared_targets else "")
    )
    # 显示哪些目录已存在、哪些会被新建
    _cli_found = [c for c in _declared_targets if (Path(repo_path) / f".{c}").exists()]
    _cli_new = [c for c in _declared_targets if c not in _cli_found]
    if _cli_found:
        await _push_log(f"  已有 CLI 目录: {', '.join('.'+c for c in _cli_found)}")
    if _cli_new:
        await _push_log(f"  将新建 CLI 目录: {', '.join('.'+c for c in _cli_new)}")

    result = await asyncio.to_thread(manager.install, pack_name, repo_path, ctx)

    if not result["success"]:
        err_msg = "; ".join(result.get("errors", ["安装失败"]))
        await _push_log(f"✗ 安装失败: {err_msg}", level="error")
        raise HTTPException(400, err_msg)

    # 记录复制的文件
    copied = result.get("copied_files", [])
    for f in copied:
        await _push_log(f"  → {f}")

    targets_str = ", ".join(result.get("installed_targets", []))
    await _push_log(f"✓ 安装完成 [{targets_str}]，共 {len(copied)} 个文件")

    if result.get("skipped"):
        for s in result["skipped"]:
            await _push_log(f"  跳过: {s}", level="warn")
    if result.get("errors"):
        for e in result["errors"]:
            await _push_log(f"  ⚠ {e}", level="warn")

    await pack_records.record_project_install(db, project_id, pack_name, result.get("installed_targets", []))

    return {
        "success": True,
        "pack_name": pack_name,
        "installed_targets": result.get("installed_targets", []),
        "skipped": result.get("skipped", []),
    }
