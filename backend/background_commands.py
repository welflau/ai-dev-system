"""Run a non-interactive CLI without opening a Windows console on the desktop.

L0 叶子模块（没有任何项目内 import）：git_manager（L2）与 app_runtime / ci_pipeline（L1）
共用，放在两边都能依赖的位置，避免 L2 反向依赖 L1。
"""
import subprocess


def run_background(*args, **kwargs):
    # Redirecting stdout/stderr alone does not prevent a window when the parent is a GUI.
    kwargs["creationflags"] = kwargs.get("creationflags", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(*args, **kwargs)
