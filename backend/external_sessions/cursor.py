"""
Cursor 会话 provider —— 只读。

存储模型（扫描阶段已经确认）：
  %APPDATA%\\Cursor\\User\\
  ├── workspaceStorage\\<hash>\\workspace.json  — {"folder": "file:///i%3A/..."}
  └── globalStorage\\state.vscdb                 — composerHeaders + cursorDiskKV
          composerHeaders(composerId, workspaceId, createdAt, lastUpdatedAt, value JSON)
          cursorDiskKV(key, value)
              composerData:<cid>   → 元数据。消息顺序以前在 fullConversationHeadersOnly；
                                    新版本改存 headerLog + composerConvHeaders:<cid>:<六位序号>
              bubbleId:<cid>:<bid> → 单条消息；type=1 user，type=2 assistant
              agentKv:blob:<hash>  → 二进制 blob，这次忽略

关键：Cursor 开着时文件被锁。sqlite3 开 URI 用 ?mode=ro&immutable=1
跳过 WAL/锁协商，纯快照读。
"""
from __future__ import annotations

import difflib
import json
import logging
import os
import re
import sqlite3
from contextlib import closing
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import ClassVar, List, Optional

from .base import (
    ExternalMessage,
    ExternalSessionDetail,
    ExternalSessionSummary,
    contains_query,
    json_object,
    match_snippet,
)

logger = logging.getLogger("external_sessions.cursor")


# ---------- 路径辅助 ----------


def _default_cursor_user_dir() -> Optional[Path]:
    """默认 %APPDATA%\\Cursor\\User；env CURSOR_USER_DIR 可覆盖（Insiders / 便携版）。"""
    env = os.environ.get("CURSOR_USER_DIR")
    if env:
        p = Path(env)
        return p if p.is_dir() else None
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    p = Path(appdata) / "Cursor" / "User"
    return p if p.is_dir() else None


def _ro_connect(path: Path) -> sqlite3.Connection:
    """
    只读 + immutable 打开 SQLite。
    - mode=ro：不建 journal/wal
    - immutable=1：声明文件不会变，SQLite 直接跳过锁协商（Cursor 独占锁打开的 db 才能被我们读）
    """
    uri = f"{path.resolve().as_uri()}?mode=ro&immutable=1"
    return sqlite3.connect(uri, uri=True)


def _norm(p: str) -> str:
    """path 归一化：正斜杠、去尾部 sep、lower（Windows 文件系统不敏感）。"""
    return p.replace("\\", "/").rstrip("/").lower()


def _uri_to_path(uri: str) -> Optional[str]:
    """
    `file:///i%3A/A_Works/OG2/P4/UE5` → `i:/A_Works/OG2/P4/UE5`
    不是 file:// 开头或解码失败就 None。
    """
    if not uri or not uri.lower().startswith("file:///"):
        return None
    tail = uri[len("file:///"):]
    try:
        return urllib.parse.unquote(tail)
    except Exception:
        return None


def _path_matches_any(path: str, norm_roots: List[str]) -> bool:
    """path 已经是原始形态；roots 必须预先 _norm 过。"""
    pn = _norm(path)
    for r in norm_roots:
        if not r:
            continue
        if pn == r or pn.startswith(r + "/"):
            return True
    return False


_IMAGE_ID_RE = re.compile(r"^[0-9a-fA-F-]{36}$")


def _sniff_image_mime(path: Path) -> str:
    """按 magic bytes 猜 content-type —— Cursor 粘贴图存的文件名统一是 .png 后缀，
    但实际字节经常是 JPEG（截图压缩导致），不能信扩展名。"""
    try:
        with path.open("rb") as f:
            head = f.read(12)
    except Exception:
        return "application/octet-stream"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"GIF87a") or head.startswith(b"GIF89a"):
        return "image/gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return "application/octet-stream"


def _ms_to_iso(ms: Optional[int]) -> str:
    if not ms:
        return ""
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc).isoformat()
    except Exception:
        return ""


# ---------- Provider ----------


def _workspace_json_paths(data: dict) -> List[str]:
    """从 workspace.json 提取目录列表。支持单根 folder 与多根 workspace (.code-workspace)。"""
    folder = data.get("folder")
    if isinstance(folder, str) and folder:
        path = _uri_to_path(folder)
        return [path] if path else []

    ws_uri = data.get("workspace")
    if not isinstance(ws_uri, str) or not ws_uri:
        return []
    ws_path_str = _uri_to_path(ws_uri)
    if not ws_path_str:
        return []
    ws_file = Path(ws_path_str)
    if not ws_file.is_file():
        return []
    try:
        ws_doc = json.loads(ws_file.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return []
    folders = ws_doc.get("folders") if isinstance(ws_doc, dict) else None
    if not isinstance(folders, list):
        return []
    out: List[str] = []
    for item in folders:
        if not isinstance(item, dict):
            continue
        if isinstance(item.get("uri"), str):
            p = _uri_to_path(item["uri"])
            if p:
                out.append(p)
                continue
        raw_p = item.get("path")
        if isinstance(raw_p, str) and raw_p:
            p_obj = Path(raw_p)
            if not p_obj.is_absolute():
                p_obj = (ws_file.parent / p_obj).resolve()
            out.append(str(p_obj))
    return out


class CursorProvider:
    name: ClassVar[str] = "cursor"

    def __init__(self, user_dir: Optional[Path] = None):
        self.user_dir = user_dir if user_dir is not None else _default_cursor_user_dir()

    @property
    def available(self) -> bool:
        """Cursor 没装 / 定位不到 User 目录 → list_sessions 返回空而不是炸。"""
        if not self.user_dir:
            return False
        return (self.user_dir / "globalStorage" / "state.vscdb").is_file()

    def _match_workspaces(self, candidate_roots: List[str]) -> List[str]:
        """遍历 workspaceStorage/*/workspace.json，返回 folder 或 .code-workspace 命中任一候选根的 hash 列表。"""
        if not self.available:
            return []
        assert self.user_dir is not None
        storage_root = self.user_dir / "workspaceStorage"
        if not storage_root.is_dir():
            return []
        norm_roots = [_norm(r) for r in candidate_roots if r]
        if not norm_roots:
            return []
        hashes: List[str] = []
        for sub in storage_root.iterdir():
            if not sub.is_dir():
                continue
            ws_json = sub / "workspace.json"
            if not ws_json.is_file():
                continue
            try:
                with ws_json.open("r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception as e:
                logger.debug("skip %s: %s", ws_json, e)
                continue
            if not isinstance(data, dict):
                continue
            paths = _workspace_json_paths(data)
            if any(_path_matches_any(p, norm_roots) for p in paths):
                hashes.append(sub.name)
        return hashes

    def list_sessions(self, candidate_roots: List[str], query: str = "") -> List[ExternalSessionSummary]:
        if not self.available:
            return []
        assert self.user_dir is not None
        hashes = self._match_workspaces(candidate_roots)
        if not hashes:
            return []
        db_path = self.user_dir / "globalStorage" / "state.vscdb"
        placeholders = ",".join("?" * len(hashes))
        q = (query or "").strip()
        try:
            with closing(_ro_connect(db_path)) as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(
                    f"SELECT composerId, workspaceId, createdAt, lastUpdatedAt, value "
                    f"FROM composerHeaders WHERE workspaceId IN ({placeholders}) "
                    f"ORDER BY lastUpdatedAt DESC",
                    hashes,
                ).fetchall()
                sessions: List[ExternalSessionSummary] = []
                need_body: List[str] = []
                for row in rows:
                    summary = _row_to_summary(row)
                    if not summary:
                        continue
                    sessions.append(summary)
                    if q and not _summary_title_hit(summary, q):
                        need_body.append(summary.id)
                snippets = _content_snippets(conn, need_body, q) if need_body else {}
        except Exception as e:
            logger.warning("read composerHeaders failed: %s", e)
            return []

        if not q:
            return sessions
        kept: List[ExternalSessionSummary] = []
        for summary in sessions:
            if _summary_title_hit(summary, q):
                kept.append(summary)
                continue
            snip = snippets.get(summary.id)
            if not snip:
                continue
            extra = dict(summary.extra or {})
            extra["match_snippet"] = snip
            summary.extra = extra
            kept.append(summary)
        return kept

    def get_session(self, composer_id: str, candidate_roots: Optional[List[str]] = None) -> Optional[ExternalSessionDetail]:
        if not self.available:
            return None
        assert self.user_dir is not None
        allowed = set(self._match_workspaces(candidate_roots)) if candidate_roots is not None else None
        db_path = self.user_dir / "globalStorage" / "state.vscdb"
        try:
            with closing(_ro_connect(db_path)) as conn:
                conn.row_factory = sqlite3.Row
                head = conn.execute(
                    "SELECT composerId, workspaceId, createdAt, lastUpdatedAt, value "
                    "FROM composerHeaders WHERE composerId = ?",
                    (composer_id,),
                ).fetchone()
                if not head or (allowed is not None and head["workspaceId"] not in allowed):
                    return None
                summary = _row_to_summary(head)
                if not summary:
                    return None
                data_row = conn.execute(
                    "SELECT value FROM cursorDiskKV WHERE key = ?",
                    (f"composerData:{composer_id}",),
                ).fetchone()
                data_json = None
                if data_row:
                    try:
                        data_json = json.loads(data_row["value"])
                    except Exception as e:
                        logger.debug("parse composerData failed: %s", e)
                order = _conversation_order(conn, composer_id, data_json)

                messages: List[ExternalMessage] = []
                for entry in order:
                    bubble_id = entry.get("bubbleId")
                    if not bubble_id:
                        continue
                    bubble_row = conn.execute(
                        "SELECT value FROM cursorDiskKV WHERE key = ?",
                        (f"bubbleId:{composer_id}:{bubble_id}",),
                    ).fetchone()
                    if not bubble_row:
                        continue
                    bubble = json_object(bubble_row["value"])
                    if bubble is None:
                        continue
                    msg = _bubble_to_msg(bubble_id, bubble, entry.get("type"))
                    # Cursor 自己会写一些彻底没内容的占位 bubble（text/thinking/toolFormerData/images
                    # 全空，tokenCount 也是 0——像是中断/恢复留下的结构性空当，Cursor 自家 UI 里也不显示），
                    # 不丢给前端渲染成一条干扰视线的"(空消息)"。
                    if msg.kind == "text" and not msg.content and not msg.images and not msg.tool_calls:
                        continue
                    messages.append(msg)

                # 每轮的 edit_file_v2 聚合成「N Files Changed」卡片（Cursor 原生 UI 同款）
                messages = _attach_files_changed(
                    lambda content_id: _fetch_content_blob(conn, content_id), messages
                )
        except Exception as e:
            logger.warning("read session %s failed: %s", composer_id, e)
            return None

        detail = ExternalSessionDetail(**summary.model_dump(), messages=messages)
        detail.message_count = len(messages)
        return detail

    def get_image(self, composer_id: str, image_id: str) -> Optional[Path]:
        """
        粘贴图实测有两种挂法（见 _bubble_to_msg 的注释），对应两套不同的找文件方式：
          1. `workspaceStorage/<workspaceId>/images/<uuid>-<variant>.png` —— glob 一下。
             实测同一个 uuid 下所有 variant 文件内容字节级相同（大概是同一张图在不同引用点
             各写了一份），随便挑第一个命中的就行，不用费劲挑"最对"的那个。
          2. bubble.context.selectedImages 里的 `path` 字段（绝对路径，文件名里嵌的 uuid
             和 JSON 里的 uuid 对不上，没法 glob）—— 只能退回去扫这个 composer 的所有 bubble，
             找 selectedImages.uuid 命中的那条，直接用它的 path。
        """
        if not self.available or not _IMAGE_ID_RE.match(image_id):
            return None
        assert self.user_dir is not None
        found = self._glob_image(composer_id, image_id)
        if found:
            return found
        return self._find_selected_image_path(composer_id, image_id)

    def _glob_image(self, composer_id: str, image_id: str) -> Optional[Path]:
        assert self.user_dir is not None
        db_path = self.user_dir / "globalStorage" / "state.vscdb"
        try:
            with closing(_ro_connect(db_path)) as conn:
                conn.row_factory = sqlite3.Row
                row = conn.execute(
                    "SELECT workspaceId FROM composerHeaders WHERE composerId = ?",
                    (composer_id,),
                ).fetchone()
        except Exception as e:
            logger.warning("read workspaceId for %s failed: %s", composer_id, e)
            return None
        if not row or not row["workspaceId"]:
            return None
        images_dir = self.user_dir / "workspaceStorage" / row["workspaceId"] / "images"
        if not images_dir.is_dir():
            return None
        matches = sorted(images_dir.glob(f"{image_id}-*"))
        return matches[0] if matches else None

    def _find_selected_image_path(self, composer_id: str, image_id: str) -> Optional[Path]:
        assert self.user_dir is not None
        db_path = self.user_dir / "globalStorage" / "state.vscdb"
        try:
            with closing(_ro_connect(db_path)) as conn:
                conn.row_factory = sqlite3.Row
                data_row = conn.execute(
                    "SELECT value FROM cursorDiskKV WHERE key = ?",
                    (f"composerData:{composer_id}",),
                ).fetchone()
                data_json = None
                if data_row:
                    try:
                        data_json = json.loads(data_row["value"])
                    except Exception:
                        data_json = None
                order = _conversation_order(conn, composer_id, data_json)
                for entry in order:
                    bubble_id = entry.get("bubbleId")
                    if not bubble_id:
                        continue
                    bubble_row = conn.execute(
                        "SELECT value FROM cursorDiskKV WHERE key = ?",
                        (f"bubbleId:{composer_id}:{bubble_id}",),
                    ).fetchone()
                    if not bubble_row:
                        continue
                    bubble = json_object(bubble_row["value"])
                    if bubble is None:
                        continue
                    sel = ((bubble.get("context") or {}).get("selectedImages")) or []
                    for img in sel:
                        if isinstance(img, dict) and img.get("uuid") == image_id and img.get("path"):
                            p = Path(img["path"])
                            try:
                                p.relative_to(self.user_dir)
                            except ValueError:
                                continue
                            if p.is_file():
                                return p
        except Exception as e:
            logger.warning("scan selectedImages for %s failed: %s", composer_id, e)
            return None
        return None


_HEADER_CHUNK_LIMIT = 65536


def _conversation_order(conn: sqlite3.Connection, composer_id: str, data_json: Optional[dict]) -> List[dict]:
    """消息顺序。

    旧库写在 composerData.fullConversationHeadersOnly。
    新版 Cursor 把顺序列拆成 composerConvHeaders:<cid>:<六位序号>，
    composerData 里只留 headerLog（chunkCount / count）。只读旧字段会得到空会话。
    两处都没有时，按 bubble 的 createdAt 排，至少把正文读出来。
    """
    inline = []
    if isinstance(data_json, dict):
        raw_inline = data_json.get("fullConversationHeadersOnly") or []
        if isinstance(raw_inline, list):
            inline = [item for item in raw_inline if isinstance(item, dict)]
    chunked = _load_header_chunks(
        conn, composer_id, data_json.get("headerLog") if isinstance(data_json, dict) else None
    )
    if len(chunked) > len(inline):
        return chunked
    if inline:
        return inline
    return _order_from_bubbles(conn, composer_id)


def _load_header_chunks(conn: sqlite3.Connection, composer_id: str, header_log) -> List[dict]:
    if not isinstance(header_log, dict):
        return []
    chunk_count = header_log.get("chunkCount")
    if not isinstance(chunk_count, int) or chunk_count <= 0:
        return []
    chunk_count = min(chunk_count, _HEADER_CHUNK_LIMIT)
    prefix = f"composerConvHeaders:{composer_id}:"
    wanted = [f"{prefix}{i:06d}" for i in range(chunk_count)]
    try:
        rows = conn.execute(
            "SELECT key, value FROM cursorDiskKV WHERE key >= ? AND key < ? ORDER BY key",
            (prefix, prefix + "\uffff"),
        ).fetchall()
    except Exception as e:
        logger.debug("read header chunks %s failed: %s", composer_id, e)
        return []
    by_key = {}
    for row in rows:
        key = row["key"] if isinstance(row, sqlite3.Row) else row[0]
        raw = row["value"] if isinstance(row, sqlite3.Row) else row[1]
        by_key[key] = raw
    merged: List[dict] = []
    for key in wanted:
        raw = by_key.get(key)
        if not raw:
            continue
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", "replace")
        try:
            chunk = json.loads(raw)
        except (ValueError, TypeError, RecursionError):
            continue
        if isinstance(chunk, list):
            merged.extend(item for item in chunk if isinstance(item, dict))
    count = header_log.get("count")
    if isinstance(count, int) and 0 <= count < len(merged):
        merged = merged[:count]
    return merged


def _order_from_bubbles(conn: sqlite3.Connection, composer_id: str) -> List[dict]:
    prefix = f"bubbleId:{composer_id}:"
    try:
        rows = conn.execute(
            "SELECT key, value FROM cursorDiskKV WHERE key >= ? AND key < ?",
            (prefix, prefix[:-1] + ";"),
        ).fetchall()
    except Exception as e:
        logger.debug("scan bubbles %s failed: %s", composer_id, e)
        return []
    items = []
    for row in rows:
        key = row["key"] if isinstance(row, sqlite3.Row) else row[0]
        raw = row["value"] if isinstance(row, sqlite3.Row) else row[1]
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", "replace")
        try:
            bubble = json.loads(raw)
        except (ValueError, TypeError, RecursionError):
            continue
        if not isinstance(bubble, dict):
            continue
        bubble_id = bubble.get("bubbleId") or key[len(prefix):]
        if not bubble_id:
            continue
        items.append((str(bubble.get("createdAt") or ""), str(bubble_id), bubble.get("type")))
    items.sort()
    return [{"bubbleId": bubble_id, "type": bubble_type} for _, bubble_id, bubble_type in items]


def _like_contains(query: str) -> str:
    """把用户输入收成 LIKE 的包含模式，% 和 _ 按字面量匹配。"""
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _summary_title_hit(summary: ExternalSessionSummary, query: str) -> bool:
    subtitle = ((summary.extra or {}).get("subtitle")) or ""
    return contains_query(summary.title, query) or contains_query(subtitle, query)


def _bubble_search_blob(bubble: dict) -> str:
    """从一条 bubble 里抽出可搜索的正文（用户文本 / 回复 / 思考 / 工具参数）。"""
    parts: List[str] = []
    text = bubble.get("text")
    if isinstance(text, str) and text.strip():
        parts.append(text)
    thinking_raw = bubble.get("thinking")
    if thinking_raw:
        try:
            th = json.loads(thinking_raw) if isinstance(thinking_raw, str) else thinking_raw
        except Exception:
            th = thinking_raw
        if isinstance(th, dict) and th.get("text"):
            parts.append(str(th["text"]))
        elif isinstance(thinking_raw, str):
            parts.append(thinking_raw)
    tfd = bubble.get("toolFormerData")
    if isinstance(tfd, dict):
        for key in ("name", "status", "rawArgs", "result", "description"):
            val = tfd.get(key)
            if isinstance(val, str) and val:
                parts.append(val)
            elif val is not None:
                try:
                    parts.append(json.dumps(val, ensure_ascii=False))
                except (ValueError, TypeError, RecursionError):
                    pass
    return "\n".join(parts)


def _content_snippets(conn: sqlite3.Connection, composer_ids: List[str], query: str) -> dict:
    """composerId → 正文命中片段。标题已经命中的 id 不要传进来。"""
    if not composer_ids or not query:
        return {}
    pattern = _like_contains(query)
    found: dict = {}
    for cid in composer_ids:
        try:
            rows = conn.execute(
                "SELECT value FROM cursorDiskKV "
                "WHERE key >= ? AND key < ? AND value LIKE ? ESCAPE '\\' LIMIT 8",
                (f"bubbleId:{cid}:", f"bubbleId:{cid};", pattern),
            ).fetchall()
        except Exception as e:
            logger.debug("search bubbles %s failed: %s", cid, e)
            continue
        snippet = ""
        for row in rows:
            raw = row["value"] if isinstance(row, sqlite3.Row) else row[0]
            if not isinstance(raw, str):
                raw = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
            try:
                bubble = json.loads(raw)
            except Exception:
                bubble = {}
            blob = _bubble_search_blob(bubble) if isinstance(bubble, dict) else ""
            snippet = match_snippet(blob, query) or match_snippet(raw, query)
            if snippet:
                break
        if snippet:
            found[cid] = snippet
    return found


# ---------- 行解析（剥离到模块级，方便单测，不依赖 Provider 实例） ----------


def _row_to_summary(row) -> Optional[ExternalSessionSummary]:
    """composerHeaders 一行 → Summary。空 draft 过滤掉。"""
    value = json_object(row["value"]) or {}
    # 空 draft（isDraft=True + isArchived=True）是"新建会话但没发出一句话"的 UI 占位，不列出
    if value.get("isDraft") and value.get("isArchived"):
        return None
    name = (value.get("name") or "").strip()
    subtitle = (value.get("subtitle") or "").strip()
    title = name or subtitle[:60] or "(未命名)"
    extra = {
        "subtitle": subtitle or None,
        "forceMode": value.get("forceMode"),
        "unifiedMode": value.get("unifiedMode"),
        "contextUsagePercent": value.get("contextUsagePercent"),
        "totalLinesAdded": value.get("totalLinesAdded"),
        "totalLinesRemoved": value.get("totalLinesRemoved"),
        "filesChangedCount": value.get("filesChangedCount"),
    }
    extra = {k: v for k, v in extra.items() if v is not None}
    return ExternalSessionSummary(
        id=row["composerId"],
        title=title,
        created_at=_ms_to_iso(row["createdAt"]),
        updated_at=_ms_to_iso(row["lastUpdatedAt"]),
        message_count=0,   # list 阶段不逐一 fetch bubble headers（太贵），detail 里再回填
        is_archived=bool(value.get("isArchived")),
        provider="cursor",
        extra=extra or None,
    )


def _bubble_to_msg(bubble_id: str, bubble: dict, order_type: Optional[int]) -> ExternalMessage:
    """
    bubble JSON → ExternalMessage。

    Cursor assistant bubble 分三种形态（通过 capabilityType / 是否有特定字段区分）：
      - **文本回复**（capabilityType=None）：`text` 字段有内容。
      - **思考**（capabilityType=30）：`text` 为空，内容在 `thinking` 字段里（JSON 字符串，含 text）。
      - **工具调用**（capabilityType=15）：`text` 为空，内容在 `toolFormerData` 字段里
        （含 name/status/rawArgs/result 等）。
    用户 bubble（type=1）就一种，`text` 字段。
    `kind` 字段把这三种形态暴露给前端，前端按 kind 分支渲染。
    """
    t = bubble.get("type", order_type)
    if t == 1:
        role = "user"
    elif t == 2:
        role = "assistant"
    else:
        role = "system"

    text = (bubble.get("text") or "").strip()
    thinking_raw = bubble.get("thinking")
    tfd = bubble.get("toolFormerData")

    kind: str = "text"
    content: str = text
    tool_calls: Optional[List[dict]] = None

    # 思考 bubble（优先级最高：assistant 的 thinking 字段非空、且 text 空）
    if thinking_raw and not text:
        kind = "thinking"
        try:
            th = json.loads(thinking_raw) if isinstance(thinking_raw, str) else thinking_raw
            content = (th.get("text") or "").strip() if isinstance(th, dict) else ""
        except Exception:
            content = ""

    # 工具调用 bubble
    elif tfd and not text:
        kind = "tool_call"
        name = (tfd.get("name") if isinstance(tfd, dict) else None) or "tool"
        status = (tfd.get("status") if isinstance(tfd, dict) else None) or ""
        # content 给前端"折叠标题"用：工具名 + 状态，前端默认折叠时能一眼看是什么
        content = f"🔧 `{name}`" + (f" · {status}" if status else "")
        tool_calls = [{"kind": "tool_call", "data": tfd}]

    # 其它可能的附加（diff / 解释器结果等），不排斥 text 气泡，一并挂上来
    for key in ("toolResults", "assistantSuggestedDiffs", "interpreterResults"):
        val = bubble.get(key)
        if val:
            tool_calls = tool_calls or []
            tool_calls.append({"kind": key, "data": val})

    # 用户粘贴/拖进来的图：实测 Cursor 有两种挂法，都要认——
    #   - 顶层 bubble.images：只给 uuid + 尺寸，没有二进制也没有 variant 文件名后缀，
    #     真正的字节要靠 CursorProvider.get_image 现查现读（workspaceStorage 里 glob）。
    #   - bubble.context.selectedImages：多给了一个 path 字段（绝对路径），但这个 uuid
    #     和文件名里嵌的 uuid 对不上，所以这种只能靠 get_image 二次扫描 bubble 拿 path。
    images: Optional[List[dict]] = None
    images_raw = bubble.get("images")
    selected_images_raw = ((bubble.get("context") or {}).get("selectedImages")) if isinstance(bubble.get("context"), dict) else None
    seen_uids: set = set()
    for src in (images_raw, selected_images_raw):
        if not isinstance(src, list):
            continue
        for img in src:
            if not isinstance(img, dict):
                continue
            uid = img.get("uuid")
            if not uid or uid in seen_uids:
                continue
            seen_uids.add(uid)
            dim = img.get("dimension") or {}
            images = images or []
            images.append({"uuid": uid, "width": dim.get("width"), "height": dim.get("height")})

    raw = {k: v for k, v in bubble.items() if k not in ("text", "type", "thinking", "toolFormerData", "images")}

    return ExternalMessage(
        id=bubble_id,
        role=role,  # type: ignore[arg-type]
        kind=kind,  # type: ignore[arg-type]
        content=content,
        created_at=bubble.get("createdAt"),  # ISO 8601 UTC（如 2026-08-03T02:15:12.462Z）
        tool_calls=tool_calls,
        images=images,
        raw=raw or None,
    )


# ---------- 「N Files Changed」聚合 ----------

# 会改文件的工具调用（实测见过 edit_file_v2；旧版名字一并兼容）
_EDIT_TOOL_NAMES = ("edit_file_v2", "edit_file", "create_file_v2", "create_file")


def _fetch_content_blob(conn, content_id: Optional[str]) -> Optional[str]:
    """
    composer.content.<sha256> → 原始文件全文。
    Cursor 把每次编辑前后的完整内容按 sha256 内容寻址存进 cursorDiskKV（实测 sha256(内容) == 键后缀），
    edit_file_v2 的 result 里给 before/after 两个 contentId，diff 一下就是该次编辑的 +/- 行数。
    """
    if not content_id:
        return None
    try:
        row = conn.execute(
            "SELECT value FROM cursorDiskKV WHERE key = ?", (content_id,)
        ).fetchone()
    except Exception:
        return None
    if not row or row["value"] is None:
        return None
    v = row["value"]
    if isinstance(v, bytes):
        try:
            v = v.decode("utf-8", errors="replace")
        except Exception:
            return None
    return v


def _diff_line_counts(before: str, after: str) -> tuple:
    """两版全文 → (新增行数, 删除行数)。unified diff 数 +/- 行（n=0 只出变更行，快）。"""
    added = removed = 0
    if before == after:
        return 0, 0
    for line in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0):
        if line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1
    return added, removed


def _attach_files_changed(blob_fetch, messages: List[ExternalMessage]) -> List[ExternalMessage]:
    """
    按轮（两次用户消息之间）聚合 edit_file_v2 调用，轮尾插入一条 kind=files_changed 的合成消息。
    同一文件一轮内多次编辑要链起来：取第一次的 before、最后一次的 after，diff 出净变化——
    逐次 diff 相加会把中间态重复计算。
    """
    out: List[ExternalMessage] = []
    turn_chains: dict = {}       # path -> {before, after}（contentId 链）
    turn_has_edit = False
    turn_last_msg: Optional[ExternalMessage] = None

    def flush() -> None:
        nonlocal turn_chains, turn_has_edit, turn_last_msg
        if turn_has_edit and turn_chains:
            files = []
            for path, ch in turn_chains.items():
                after = blob_fetch(ch["after"]) if ch["after"] else None
                if after is None:
                    continue
                before = blob_fetch(ch["before"]) if ch["before"] else ""
                if before is None:
                    before = ""
                added, removed = _diff_line_counts(before, after)
                # 统一 diff 文本（n=3 上下文），前端 files_changed 卡片展开渲染用。
                # 过长截断，避免一次会话几百次编辑把响应撑爆。
                diff_text = "\n".join(difflib.unified_diff(
                    before.splitlines(), after.splitlines(),
                    fromfile="a/" + path.replace("\\", "/"),
                    tofile="b/" + path.replace("\\", "/"),
                    lineterm="", n=3,
                ))
                if len(diff_text) > 16384:
                    diff_text = diff_text[:16384] + "\n…（diff 过长已截断）"
                files.append({
                    "path": path,
                    "file": path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1],
                    "added": added,
                    "removed": removed,
                    "is_new": before == "",
                    "after_lines": len(after.splitlines()),
                    "diff": diff_text,
                })
            if files:
                out.append(ExternalMessage(
                    id=f"files-changed-{len(out)}",
                    role="assistant",
                    kind="files_changed",
                    content="",
                    created_at=(turn_last_msg.created_at if turn_last_msg else None),
                    tool_calls=[{"kind": "files_changed", "data": {"files": files}}],
                ))
        turn_chains = {}
        turn_has_edit = False
        turn_last_msg = None

    for msg in messages:
        if msg.role == "user":
            flush()
            out.append(msg)
            continue

        if msg.kind == "tool_call" and msg.tool_calls:
            for tc in msg.tool_calls:
                data = tc.get("data") if isinstance(tc, dict) else None
                if not isinstance(data, dict):
                    continue
                if (data.get("name") or "") not in _EDIT_TOOL_NAMES:
                    continue
                if data.get("status") != "completed":
                    continue
                params = json_object(data.get("params") or "{}")
                result = json_object(data.get("result") or "{}")
                if params is None or result is None:
                    continue
                path = params.get("relativeWorkspacePath") or ""
                if not path:
                    path = (json_object(data.get("rawArgs")) or {}).get("path")
                if not isinstance(path, str) or not path:
                    continue
                turn_has_edit = True
                ch = turn_chains.get(path)
                if ch is None:
                    turn_chains[path] = {
                        "before": result.get("beforeContentId") or "",
                        "after": result.get("afterContentId") or "",
                    }
                elif result.get("afterContentId"):
                    ch["after"] = result["afterContentId"]

        out.append(msg)
        turn_last_msg = msg

    flush()
    return out
