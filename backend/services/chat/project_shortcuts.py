"""助手的本地项目快捷卡片与显式文件引用。"""
from pathlib import Path
import os
import logging

import project_draft

logger = logging.getLogger(__name__)

import re as _re

_PATH_RE = _re.compile(
    r'^'
    r'(?:'
    r'[A-Za-z]:[/\\]'       # Windows: C:\ 或 C:/
    r'|'
    r'[/\\]{1,2}\w'         # Unix /home 或 \\server
    r')'
    r'[^\n\r"\'<>|?*\x00-\x1f]*'
    r'$',
    _re.UNICODE,
)


async def _detect_and_handle_path(message: str, projects: list) -> dict | None:
    """
    检测消息是否是本地路径。
    是路径 → 调 scan-directory，返回 confirm_project action dict（供前端渲染卡片）。
    否则返回 None。
    """
    text = message.strip().strip('"\'')
    if not _PATH_RE.match(text):
        return None

    # 路径需存在
    abs_path = os.path.abspath(text)
    if not os.path.isdir(abs_path):
        return None

    # 检查是否已有项目
    for p in projects:
        if p.get("git_repo_path") == abs_path:
            return {
                "type": "switch_project",
                "project_id": p["id"],
                "project_name": p["name"],
                "message": f"项目「{p['name']}」已存在，正在切换…",
            }

    scan = await project_draft.scan_for_card(abs_path)

    if scan.get("already_exists"):
        return {
            "type": "switch_project",
            "project_id": scan["project_id"],
            "project_name": scan["project_name"],
            "message": f"项目「{scan['project_name']}」已存在，正在切换…",
        }

    return {
        "type": "confirm_project",
        "name": scan.get("project_name", os.path.basename(abs_path)),
        "local_repo_path": abs_path,
        "git_remote_url": scan.get("git_remote_url", ""),
        "tech_stack": scan.get("tech_stack", ""),
        "description": "",
        "traits": scan.get("traits", []),
        "detected_traits": scan.get("detected_traits", []),
        "preset_id": scan.get("suggested_preset"),
        "mode": scan.get("suggested_mode", "manual"),
        "extra_paths": scan.get("extra_paths", []),
        "engine_path": scan.get("engine_path"),
        "engine_path_warning": scan.get("engine_path_warning"),
        "root_vcs": scan.get("root_vcs", "none"),
        "p4_info": scan.get("p4_info"),
        "scan_result": scan,
    }


import re as _re2

_OPEN_PROJECT_RE = _re2.compile(
    r'(?:打开|进入|切换到|切换至|跳转到|open|switch\s+to)\s*[「【\[]?(.+?)[」】\]]?\s*(?:项目)?$',
    _re2.IGNORECASE,
)


async def _detect_open_project(message: str, projects: list) -> dict | None:
    """检测「打开/进入 xxx 项目」意图，直接返回 open_project action，跳过 LLM。"""
    text = message.strip()
    m = _OPEN_PROJECT_RE.search(text)
    if not m:
        return None
    name_hint = m.group(1).strip()
    if not name_hint:
        return None

    # 精确匹配 → 模糊匹配
    matched = None
    name_lower = name_hint.lower()
    for p in projects:
        pname = (p.get("name") or "").lower()
        if pname == name_lower:
            matched = p
            break
    if not matched:
        for p in projects:
            pname = (p.get("name") or "").lower()
            if pname and (name_lower in pname or pname in name_lower):
                matched = p
                break

    if not matched:
        return None

    return {
        "type": "open_project",
        "project_id": matched["id"],
        "name": matched.get("name", ""),
        "message": f"正在打开项目「{matched.get('name', '')}」…",
    }


_NEW_H5_RE = _re2.compile(
    r'(新建|创建|做个|做一个|出确认卡片|出卡片).{0,48}(H5|h5|Phaser|phaser|网页.?游戏|小游戏)'
    r'|(H5|h5|Phaser|phaser|网页.?游戏|小游戏).{0,48}(新建|创建|出确认卡片|出卡片)',
    _re2.IGNORECASE,
)


async def _detect_new_h5_project(message: str) -> dict | None:
    """新建 H5/Phaser 项目时直接出确认卡，不依赖 CLI tool_use。"""
    text = (message or "").strip()
    if not text or not _NEW_H5_RE.search(text):
        return None
    result = await project_draft.prepare({
        "name": "PhaserGame",
        "traits": [
            "platform:web", "category:game", "engine:none",
            "framework:phaser", "lang:typescript",
        ],
        "description": "H5 网页游戏（Phaser 3 + TypeScript）",
        "mode": "auto",
    })
    if not result.success:
        logger.warning("H5 新建项目拦截失败: %s", result.error)
        return None
    logger.info("H5 新建项目拦截：直接出 confirm_project 卡")
    return result.data


def _private_reference(path):
    name = path.name.lower()
    return (name == ".env" or name.startswith(".env.") or name == "auth.json"
            or name.endswith((".pem", ".key", ".pfx", ".p12"))
            or any(part.lower() == ".codex" for part in path.parts))


def _expand_file_refs(message: str) -> tuple[str, list[str]]:
    """A-4: 展開 @file 引用。

    識別 @/path/to/file 或 @C:/path/to/file 語法，
    讀取文件內容並作為附件注入消息。

    Returns:
        (expanded_message, file_warnings)
        expanded_message: 原消息 + 文件內容附件塊
        file_warnings: 讀取失敗的文件警告列表
    """
    # 匹配 @/path 或 @C:/path 或 @../path 形式（不匹配 @用戶名 形式）
    pattern = _re.compile(r'@([A-Za-z]:[/\\][^\s,;]+|[./~][^\s,;]*|/[^\s,;]+)')
    matches = pattern.findall(message)
    if not matches:
        return message, []

    attachments = []
    warnings = []
    for raw_path in matches:
        try:
            p = Path(raw_path.replace('\\', '/'))
            if not p.exists():
                warnings.append(f"@{raw_path}：文件不存在")
                continue
            if not p.is_file():
                warnings.append(f"@{raw_path}：不是文件")
                continue
            # 大小限制 100KB
            size = p.stat().st_size
            if size > 100_000:
                warnings.append(f"@{raw_path}：文件過大（{size//1024}KB，限 100KB）")
                continue
            # 安全檢查：不讀取密鑰文件
            target = p.resolve(strict=True)
            if any(_private_reference(path) for path in (p, target)):
                warnings.append(f"@{raw_path}：安全限制，不允許讀取密鑰文件")
                continue
            with target.open("rb") as handle:
                data = handle.read(100_001)
            if len(data) > 100_000:
                warnings.append(f"@{raw_path}：文件過大（限 100KB）")
                continue
            content = data.decode("utf-8", errors="replace")
            attachments.append(
                f"\n\n---\n**附件：{p.name}**（`{raw_path}`）\n```\n{content[:8000]}\n```"
            )
        except Exception as e:
            warnings.append(f"@{raw_path}：讀取失敗（{e}）")

    if not attachments and not warnings:
        return message, []

    expanded = message
    for attach in attachments:
        expanded += attach
    if warnings:
        expanded += "\n\n> ⚠️ 部分文件引用失敗：" + "；".join(warnings)
    return expanded, warnings
