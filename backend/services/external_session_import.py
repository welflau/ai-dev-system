"""导入外部会话：先准备本次图片，整段会话提交后才登记素材。"""
import json
import logging
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4
from typing import Optional

from anyio import to_thread
from config import BASE_DIR
from external_sessions.cursor import _sniff_image_mime
from materials.registry import material_registry
from repositories import chat_recording
from time_utils import utc_now
from utils import generate_id, now_iso

logger = logging.getLogger(__name__)
_IMAGE_FORMATS = {"image/png":"png", "image/jpeg":"jpeg", "image/gif":"gif", "image/webp":"webp"}


class EmptyHistory(ValueError):
    pass


def _parse_iso(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def _apply_scope(msgs, req):
    """按 scope 裁剪文字轮次列表。"""
    if req.scope == "last_n" and req.n and req.n > 0:
        return msgs[-req.n:]
    if req.scope == "last_days" and req.days and req.days > 0:
        cutoff = utc_now() - timedelta(days=req.days)
        return [m for m in msgs if (dt := _parse_iso(m.created_at)) is None or dt.timestamp() >= cutoff.timestamp()]
    return msgs


def _coalesce_turns(msgs) -> list:
    """合并连续同 role 的文字消息，保证 user/assistant 交替；图片并到对应消息上。"""
    turns = []
    for m in msgs:
        images = [img for img in (m.images or []) if isinstance(img, dict) and img.get("uuid")]
        text = (m.content or "").strip()
        if not text and not images:
            continue
        if turns and turns[-1]["role"] == m.role:
            last = turns[-1]
            if text:
                last["text"] = (last["text"] + "\n" + text).strip()
            last["images"].extend(images)
            if not last.get("created_at") and m.created_at:
                last["created_at"] = m.created_at
        else:
            turns.append({"role": m.role, "text": text, "images": images, "created_at": m.created_at})
    return turns


def _pictures(project_id, provider, session_id, images, created):
    reader = getattr(provider, "get_image", None)
    if not reader or not images:
        return []
    root = (BASE_DIR / "chat_images").resolve()
    folder = (root / project_id).resolve()
    if folder.parent != root:
        raise ValueError("无效的项目图片目录")
    urls = []
    for img in images:
        try:
            source = reader(session_id, img["uuid"])
        except (OSError, ValueError):
            logger.debug("读取外部会话图片失败", exc_info=True)
            continue
        if not source:
            continue
        ext = _IMAGE_FORMATS.get(_sniff_image_mime(Path(source)))
        if not ext:
            continue
        name = f"{uuid4().hex}.{ext}"
        dest = folder / name
        try:
            folder.mkdir(parents=True, exist_ok=True)
            with Path(source).open("rb") as inp, dest.open("xb") as out:
                created.append(dest)
                shutil.copyfileobj(inp, out)
        except OSError:
            if dest in created:
                dest.unlink(missing_ok=True)
                created.remove(dest)
            logger.debug("忽略无法复制的外部图片", exc_info=True)
            continue
        urls.append(f"/chat-images/{project_id}/{name}")
    return urls


async def import_history(store, project_id, provider_name, provider, detail, req):
    messages = [m for m in detail.messages if m.role in ("user","assistant") and m.kind == "text"]
    turns = _coalesce_turns(_apply_scope(messages, req))
    if not turns:
        raise EmptyHistory("该会话没有可导入的文字消息")
    sid = generate_id("sess-")
    label = {"cursor":"Cursor", "claude":"Claude Code", "codebuddy":"CodeBuddy"}.get(provider_name, provider_name)
    title = ((detail.title or "").strip() or "外部会话") + f" · {label} 导入"
    rows, images, created = [], [], []
    try:
        for t in turns:
            mid = generate_id("MSG")
            urls = await to_thread.run_sync(_pictures, project_id, provider, detail.id, t["images"], created)
            rows.append((mid, project_id, t["role"], t["text"], json.dumps(urls, ensure_ascii=False) if urls else None,
                         sid, t.get("created_at") or now_iso()))
            if urls:
                images.append((mid, urls))
        await chat_recording.import_history(store, sid, project_id, title, rows)
    except BaseException:
        for dest in created:
            try:
                dest.unlink(missing_ok=True)
            except OSError:
                logger.warning("清理未导入的会话图片失败", exc_info=True)
        raise
    for mid, urls in images:
        try:
            await material_registry.attach_urls(session_id=sid, project_id=project_id, urls=urls, origin="import",
                message_id=mid, metadata={"provider":provider_name, "external_session_id":detail.id})
        except Exception:
            logger.warning("登记导入图片失败", exc_info=True)
    return {"session_id":sid, "title":title, "message_count":len(rows)}
