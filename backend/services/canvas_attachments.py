"""Project brief inputs live directly in the upload-docs destination, not on tickets."""
import re
from pathlib import Path, PureWindowsPath

from git_manager import PROJECTS_DIR

PREVIEW_BYTES = 256 * 1024
TEXT_TYPES = {".txt", ".md", ".markdown", ".rst", ".csv", ".json", ".yaml", ".yml", ".toml",
              ".xml", ".html", ".htm", ".log", ".conf", ".ini"}


def _directory(project):
    root = Path(project.get("git_repo_path") or PROJECTS_DIR / project["id"]).resolve()
    directory = root / "docs" / "Design"
    return directory if directory.resolve() == directory and directory.is_dir() else None


def _document(directory, name):
    if (not directory or not name or name.startswith(".") or name[-1] in " ."
            or PureWindowsPath(name).name != name or ":" in name or any(ord(c) < 32 for c in name)):
        return None
    path = directory / name
    return path if path.resolve() == path and path.is_file() else None


def list_documents(project, requirements):
    directory = _directory(project)
    if not directory:
        return []
    result = []
    for entry in sorted(directory.iterdir(), key=lambda p: p.name.casefold()):
        file = _document(directory, entry.name)
        if not file:
            continue
        rel = "docs/Design/" + file.name
        # Match a complete project-relative path, not a basename, suffix or external path.
        ref = re.compile(r"(?<![\w/:.\-])" + re.escape(rel) + r"(?=$|[\s)`]|\"|'|[，。；、：）】》])")
        result.append({"name":file.name, "path":rel, "text_preview":file.suffix.lower() in TEXT_TYPES,
                       "requirements":[r["id"] for r in requirements if ref.search((r["description"] or "").replace("\\","/"))]})
    return result


def document(project, name):
    return _document(_directory(project), name)


def preview(file):
    with file.open("rb") as stream:
        raw = stream.read(PREVIEW_BYTES + 1)
    return {"content":raw[:PREVIEW_BYTES].decode("utf-8-sig", errors="replace"), "truncated":len(raw)>PREVIEW_BYTES}
