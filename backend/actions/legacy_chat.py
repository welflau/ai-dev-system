"""旧文本协议的动作装配入口。只有宿主提供的固定标签可以创建动作。"""
from collections.abc import Callable

from actions.base import ActionBase

_resolve: Callable[[str], ActionBase | None] | None = None


def install_legacy_resolver(resolve: Callable[[str], ActionBase | None]) -> None:
    global _resolve
    _resolve = resolve


def create_legacy_action(tag: str) -> ActionBase | None:
    if _resolve is None:
        raise RuntimeError("未装配旧聊天动作")
    return _resolve(tag)
