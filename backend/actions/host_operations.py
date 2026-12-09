"""HTTP 入口使用的宿主动作契约。该集合不参与插件发现，也不对模型暴露。"""
from collections.abc import Callable, Mapping
from typing import Any

from actions.base import ActionBase

_NAMES = frozenset({"create_project", "pause_requirement", "pause_requirements_batch", "resume_requirement", "competitor_analysis"})
_catalog: Mapping[str, type[ActionBase]] = {}
_factory: Callable[[str], ActionBase] | None = None


def install_host_operations(catalog: Mapping[str, type[ActionBase]], factory: Callable[[str], ActionBase]):
    global _catalog, _factory
    _catalog, _factory = catalog, factory


def server_action(name: str) -> ActionBase:
    if name not in _NAMES:
        raise ValueError(f"未知的宿主操作：{name}")
    if _factory is None:
        raise RuntimeError("宿主操作未装配")
    return _factory(name)


def catalog_action(name: str) -> ActionBase | None:
    cls = _catalog.get(name)
    return cls() if cls else None


def catalog_descriptions() -> list[dict[str, Any]]:
    return [{"name":name, "description":cls().description} for name, cls in _catalog.items()]
