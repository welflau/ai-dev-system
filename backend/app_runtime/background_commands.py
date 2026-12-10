"""Run a non-interactive CLI without opening a Windows console on the desktop.

实现已移到 L0 叶子模块 background_commands（git_manager 在 L2，不能依赖本包）；
这里保留原路径的再导出，既有调用方不用改。
"""
from background_commands import run_background

__all__ = ["run_background"]
