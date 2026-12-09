"""项目目录里的生图阻塞标记，供工具执行与人工恢复共用。"""
import json
from pathlib import Path
from typing import Any, Dict, Optional

IMAGE_BLOCKED_MARKER = ".ads-image-blocked.json"
IMAGE_BLOCK_STOP = (
    "生图后端失败，已停止本 skill 的生图。"
    "禁止重试 gen_image，禁止 confirm_video_gate。"
    "写完已有文本后立即 done，工单转人工处理（检查 LIGHTAI_API_KEY / 引擎）。"
)


def write_image_blocked_marker(
    root: Path, error: str, extra: Optional[Dict[str, Any]] = None,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    payload = {
        "type": "image_gen_blocked",
        "image_blocked": True,
        "needs_human": True,
        "error": error,
        **(extra or {}),
    }
    path = root / IMAGE_BLOCKED_MARKER
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def read_image_blocked_marker(root: Optional[Path]) -> Optional[Dict[str, Any]]:
    if root is None:
        return None
    base = Path(root)
    paths = [base / IMAGE_BLOCKED_MARKER]
    if base.is_dir():
        paths.extend(sorted(base.glob(f"*/{IMAGE_BLOCKED_MARKER}")))
    for path in paths:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            continue
        if isinstance(data, dict) and (
            data.get("image_blocked") or data.get("needs_human")
        ):
            return data
    return None


def clear_image_blocked_markers(root: Optional[Path]) -> int:
    """恢复工单重跑 visual 前清掉生图阻塞标记，否则新一轮仍会拒绝 gen_image。"""
    if root is None:
        return 0
    base = Path(root)
    paths = [base / IMAGE_BLOCKED_MARKER]
    if base.is_dir():
        paths.extend(base.glob(f"*/{IMAGE_BLOCKED_MARKER}"))
    n = 0
    for path in paths:
        try:
            if path.is_file():
                path.unlink()
                n += 1
        except OSError:
            continue
    return n
