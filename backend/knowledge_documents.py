"""项目与全局知识文档的目录约定；按需创建。"""
from pathlib import Path
import re

from config import BASE_DIR

GLOBAL_DOCS_DIR = BASE_DIR / "docs"
PROJECTS_DIR = BASE_DIR / "projects"


def safe_filename(name: str) -> str:
    name = re.sub(r"[^\w\-. ]", "", name).strip()
    if not name.endswith(".md"):
        name += ".md"
    return name


def docs_dir(project_id: str | None, *, global_dir=None, projects_dir=None) -> Path:
    if project_id:
        path = (projects_dir if projects_dir is not None else PROJECTS_DIR) / project_id / "docs"
    else:
        path = global_dir if global_dir is not None else GLOBAL_DOCS_DIR
    path.mkdir(parents=True, exist_ok=True)
    return path
