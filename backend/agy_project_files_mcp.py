"""Session-scoped, read-only file name search for CLI project chat."""
from collections import deque
from fnmatch import fnmatchcase
import os
from pathlib import Path
import stat
import sys
from time import monotonic


_SKIP = {"binaries", "build", "deriveddatacache", "intermediate", "node_modules", "saved", "venv"}
_PRIORITY = {"content", "source", "config", "plugins"}
_ANIMATION_DIRS = {"3c", "animation", "animations", "blueprint", "blueprints", "character",
                   "characters", "gameplay", "main", "player", "players"}
_HIDDEN = _SKIP | {"auth.json"}
_MAX_RESULTS = 80
PROJECT_FILES_SERVER = "ads_project_files"


def project_files_command(cwd: str) -> list[str]:
    executable = Path(sys.executable)
    windowless = executable.with_name("pythonw.exe")
    if sys.platform == "win32" and windowless.is_file():
        executable = windowless
    return [str(executable), "-I", str(Path(__file__).resolve()), cwd]


def _visible(name):
    return not name.startswith(".") and name.casefold() not in _HIDDEN


def find_files(root: Path, pattern: str, directory: str = ".") -> dict:
    if not pattern or len(pattern) > 128 or any(c in pattern for c in "/\\:"):
        raise ValueError("Use a file-name glob such as ABP_*.uasset, without directory components.")
    relative = Path(directory)
    if relative.anchor or any(not _visible(part) for part in relative.parts):
        raise ValueError("Use a directory relative to the project root.")
    try:
        start = (root / relative).resolve(strict=True)
        if not all(_visible(part) for part in start.relative_to(root).parts) or not start.is_dir():
            raise ValueError
    except (OSError, ValueError):
        raise ValueError("Directory does not exist inside the searchable project tree.") from None

    deadline = monotonic() + 6
    pending, files = deque([start]), []
    pattern = pattern.casefold()
    animation_blueprint = pattern.lstrip("*").startswith("abp") and pattern.endswith(".uasset")
    while pending:
        if monotonic() > deadline:
            return {"files": sorted(files), "truncated": True}
        folder = pending.popleft()
        children = []
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if monotonic() > deadline:
                        return {"files": sorted(files), "truncated": True}
                    name = entry.name
                    if not _visible(name):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if os.name == "nt" and entry.stat(follow_symlinks=False).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                            continue
                        children.append((name.casefold(), Path(entry.path)))
                    elif fnmatchcase(name.casefold(), pattern) and entry.is_file(follow_symlinks=False):
                        if len(files) == _MAX_RESULTS:
                            return {"files": sorted(files), "truncated": True}
                        files.append(Path(entry.path).relative_to(root).as_posix())
        except OSError:
            continue
        # Visit likely Animation Blueprint folders before large art trees exhaust the budget.
        children.sort(key=lambda item: (item[0] not in _PRIORITY, item[0] == "engine", item[0]))
        preferred = []
        for name, path in children:
            if animation_blueprint and name in _ANIMATION_DIRS:
                preferred.append(path)
            else:
                pending.append(path)
        pending.extendleft(reversed(preferred))
    return {"files": sorted(files), "truncated": False}


def main():
    from mcp.server.fastmcp import FastMCP

    project = Path(sys.argv[1]).resolve(strict=True)
    server = FastMCP(PROJECT_FILES_SERVER)

    @server.tool()
    def find_project_files(pattern: str, directory: str = ".") -> dict:
        """Find project files by case-insensitive filename glob (e.g. ABP_*.uasset).

        Optional directory narrows the search and is relative to the project root.
        Returns relative paths only. If truncated, narrow the glob or directory.
        """
        return find_files(project, pattern, directory)

    server.run(transport="stdio")


if __name__ == "__main__":
    main()
