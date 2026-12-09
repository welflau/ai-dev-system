"""Register a user-supplied Markdown skill in its project."""
import logging
import re
from pathlib import Path
from repositories import skill_settings

logger = logging.getLogger("api.skills")


def _extract_skill_name(content: str) -> str:
    """从 .md 内容提取 Skill 显示名：优先 frontmatter name 字段，其次第一个 # 标题"""
    # frontmatter
    fm_match = re.match(r"^---\s*\n(.*?)\n---\s*\n", content, re.DOTALL)
    if fm_match:
        for line in fm_match.group(1).splitlines():
            m = re.match(r"^\s*name\s*:\s*(.+)", line)
            if m:
                return m.group(1).strip().strip('"\'')
    # 第一个 # 标题
    for line in content.splitlines():
        line = line.strip()
        if line.startswith("# "):
            return line[2:].strip()
    return ""


async def register(db, root, project_id, filename, content):
    # 文件名 → skill_id（去后缀 + 安全化）
    stem = Path(filename).stem
    safe_stem = re.sub(r"[^\w\-]", "-", stem).strip("-") or "custom"
    skill_id = f"custom.{safe_stem}"

    # 存文件
    skill_dir = root / project_id
    skill_dir.mkdir(parents=True, exist_ok=True)
    skill_file = skill_dir / f"{safe_stem}.md"
    skill_file.write_text(content, encoding="utf-8")
    relative_path = f"{project_id}/{safe_stem}.md"

    # 提取文件第一行非空文本作为 custom_name（若 frontmatter 有 name 字段则用之）
    custom_name = _extract_skill_name(content) or safe_stem

    # 写入 project_skills 表
    await skill_settings.register_custom(db, project_id, skill_id, custom_name, relative_path)

    logger.info("自定义 Skill 上传: project=%s skill_id=%s file=%s", project_id, skill_id, relative_path)
    return {
        "ok": True,
        "skill_id": skill_id,
        "name": custom_name,
        "path": relative_path,
        "project_id": project_id,
    }
