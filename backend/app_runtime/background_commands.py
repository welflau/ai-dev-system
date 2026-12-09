"""Run a non-interactive CLI without opening a Windows console on the desktop."""
import subprocess


def run_background(*args, **kwargs):
    # Redirecting stdout/stderr alone does not prevent a window when the parent is a GUI.
    kwargs["creationflags"] = kwargs.get("creationflags", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(*args, **kwargs)
