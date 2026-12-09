"""写入聊天图片、从已保存的项目会话重建模型上下文。"""
import config
import asyncio
import base64
import json
import logging
import uuid
from pathlib import Path
from repositories import chat_recording

logger = logging.getLogger(__name__)


def _history_images_to_blocks(images_json, max_images: int = 3) -> list:
    """把 chat_messages.images_json（/chat-images/... URL 列表）读成 Anthropic image blocks。

    历史里重建真实图片（base64），让 LLM 真正看到最近几轮带图的上下文。
    单条消息最多带 max_images 张，避免一张消息几十张图把 token 打爆。
    """
    if isinstance(images_json, str):
        try:
            urls = json.loads(images_json) or []
        except (ValueError,TypeError):
            urls = []
    else:
        urls = images_json or []
    if not isinstance(urls, list) or not urls:
        return []

    root = (config.BASE_DIR / "chat_images").resolve()

    _MEDIA = {"png": "image/png", "jpeg": "image/jpeg", "jpg": "image/jpeg",
              "gif": "image/gif", "webp": "image/webp"}
    blocks = []
    for url in urls[:max_images]:
        try:
            rel = str(url).lstrip("/")
            if rel.startswith("chat-images/"):
                rel = rel[len("chat-images/"):]
            fpath = (root / rel).resolve()
            if not fpath.is_relative_to(root) or fpath.suffix.lower().lstrip(".") not in _MEDIA or not fpath.is_file():
                continue
            data = fpath.read_bytes()
            ext = rel.rsplit(".", 1)[-1].lower() if "." in rel else "png"
            media_type = _MEDIA.get(ext, "image/png")
            blocks.append({
                "type": "image",
                "source": {"type": "base64", "media_type": media_type, "data": base64.b64encode(data).decode()},
            })
        except (OSError,ValueError,RuntimeError) as e:
            logger.warning("历史图片读取失败: %s", e)
    return blocks


async def load_history(
    store,
    session_id: str,
    project_id: str,
    limit: int = 30,
) -> list:
    """从 DB 加载 session 历史，用于 LLM 上下文组装（Session Resume 核心）。

    - poisoned session 返回空列表，避免坏上下文污染新对话
    - 每条 content 截断至 8000 字，防止历史占用过多 token
    - 取最近 limit 条，按 created_at 正序返回（最老→最新），符合 Anthropic messages 格式
    """
    rows = await chat_recording.history_window(store, project_id, session_id, limit)
    result = []
    for r in rows:
        content = r["content"] or ""
        if len(content) > 8000:
            content = content[:8000] + "\n…（内容已截断）"
        blocks = await asyncio.to_thread(_history_images_to_blocks, r["images_json"]) if r.get("images_json") else []
        if blocks:
            content = blocks + ([{"type": "text", "text": content}] if content.strip() else [])
        result.append({"role": r["role"], "content": content})
    return result


def _write_images(project_id: str, images: list) -> list:
    """将 base64 data URL 图片列表保存为文件，返回可访问的 URL 列表"""
    image_urls = []
    root = (config.BASE_DIR / "chat_images").resolve()
    chat_images_dir = (root / project_id).resolve()
    if Path(project_id).name != project_id or chat_images_dir == root or not chat_images_dir.is_relative_to(root):
        raise ValueError("非法项目目录")
    chat_images_dir.mkdir(parents=True, exist_ok=True)
    for data_url in images:
        try:
            header, b64data = data_url.split(",", 1)
            ext = header.split(";")[0].split("/")[-1]
            ext = ext if ext in ("png", "jpeg", "gif", "webp") else "png"
            filename = f"{uuid.uuid4().hex}.{ext}"
            file_path = chat_images_dir / filename
            file_path.write_bytes(base64.b64decode(b64data))
            image_urls.append(f"/chat-images/{project_id}/{filename}")
        except Exception as e:
            logger.warning("图片保存失败，已跳过: %s", e)
    return image_urls


async def _save_images(project_id: str, images: list) -> list:
    return await asyncio.to_thread(_write_images, project_id, images)

