"""公共工具发现协议。宿主装配四个保留名字，插件不能通过同名扫描项覆盖它们。"""
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

PUBLIC_TOOL_NAMES = frozenset({"write_file", "read_file", "shell", "gen_image"})


@dataclass(frozen=True)
class ToolOptions:
    allowed_exts: Any = None
    write_mode: str = "skill"
    subdir: str = ""


_factories: dict[str, Callable[[ToolOptions], Any]] = {}


def install_public_factories(factories: Mapping[str, Callable[[ToolOptions], Any]]) -> None:
    if factories.keys() != PUBLIC_TOOL_NAMES:
        raise ValueError("宿主必须为每个公共工具提供一个工厂")
    _factories.update(factories)


def create_public_tool(name: str, options: ToolOptions):
    return _factories[name](options)
