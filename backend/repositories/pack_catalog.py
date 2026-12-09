"""只读配置包目录与按特征推荐的顺序。"""
import json
import logging
from pathlib import Path
from typing import Any, Dict, List

logger = logging.getLogger(__name__)
_PACKS_DIR = Path(__file__).resolve().parents[1] / "config_packs"

# traits → pack 名称映射
_TRAIT_PACK_MAP: Dict[str, List[str]] = {
    "engine:ue5":       ["ue5-dev", "ue5-prod-skills"],
    "engine:ue4":       ["ue5-dev", "ue5-prod-skills"],
    "engine:godot":     ["godot-dev"],
    "engine:unity":     ["unity-dev"],
    "platform:web":     ["web-dev"],
    "framework:react":  ["web-dev", "typescript-quality"],
    "framework:vue":    ["web-dev", "typescript-quality"],
    "lang:typescript":  ["typescript-quality"],
    "vcs:git":          ["git-workflow", "code-quality", "vibe-workflow"],
    "category:game":    ["game-dev", "git-workflow", "vibe-workflow"],
    "category:app":     ["git-workflow", "vibe-workflow", "ai-workflow"],
    "category:ai":      ["ai-workflow"],
    "category:content": ["content-creation"],
}


def list_packs(root=None) -> List[Dict[str, Any]]:
    """返回所有可用 Pack 的元数据列表。"""
    root = _PACKS_DIR if root is None else root
    packs = []
    if not root.exists():
        return packs
    for pack_dir in sorted(root.iterdir()):
        meta_file = pack_dir / "pack.json"
        if pack_dir.is_dir() and meta_file.exists():
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
                meta["_dir"] = str(pack_dir)
                packs.append(meta)
            except Exception as e:
                logger.warning("读取 pack.json 失败 %s: %s", pack_dir, e)
    return packs


def get_recommended_packs(traits: List[str]) -> List[str]:
    """根据 traits 返回推荐 pack 名称（去重、保序）。"""
    traits = traits or []
    is_video = "category:video" in traits or "pipeline:video" in traits
    seen: set = set()
    result: List[str] = []
    for trait in traits:
        for pack_name in _TRAIT_PACK_MAP.get(trait, []):
            if is_video and pack_name == "web-dev":
                continue
            if pack_name not in seen:
                seen.add(pack_name)
                result.append(pack_name)
    return result
