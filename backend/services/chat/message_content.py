"""聊天的多模态用户内容与 SSE 编码。"""
import json
import logging
from typing import List, Optional

logger = logging.getLogger(__name__)


def _build_user_content(text: str, images: Optional[List[str]] = None):
    """
    构建用户消息 content。
    无图片时返回字符串；有图片时返回 Anthropic vision content blocks 列表。
    data URL 格式：data:image/png;base64,<base64data>
    """
    if not images:
        return text

    content = []
    for data_url in images:
        try:
            header, b64data = data_url.split(",", 1)
            media_type = header.split(";")[0].split(":")[1]
            if media_type not in ("image/jpeg", "image/png", "image/gif", "image/webp"):
                media_type = "image/jpeg"
            content.append({
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": media_type,
                    "data": b64data,
                }
            })
        except (AttributeError, IndexError, ValueError) as ex:
            logger.warning("图片解析失败，已跳过: %s", ex)

    # 纯图片时 text 为空：空 text block 会被 Anthropic API 拒绝，需占位或跳过
    if text.strip():
        content.append({"type": "text", "text": text})
    elif not content:
        content.append({"type": "text", "text": "（用户发送了图片，请查看并分析）"})
    return content


def _sse(event: str, data: dict) -> bytes:
    """格式化一条 SSE 消息"""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode("utf-8")
