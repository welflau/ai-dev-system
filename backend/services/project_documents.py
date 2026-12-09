"""Extract project briefs and import uploaded design documents."""
import logging
from pathlib import PureWindowsPath

import chardet

from fastapi import HTTPException

logger = logging.getLogger("api.projects")


async def _combined_text(files):
    MAX_TOTAL_CHARS = 60000   # 送给 LLM 的最大字符数
    SUPPORTED_EXT = {".txt", ".md", ".markdown", ".rst", ".csv",
                     ".json", ".yaml", ".yml", ".toml", ".xml",
                     ".html", ".htm", ".log", ".conf", ".ini"}

    texts = []
    for f in files:
        raw = await f.read()
        if not raw:
            continue
        # 只处理文本文件
        name = f.filename or ""
        ext = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
        # 如果不在白名单则跳过（防止二进制文件乱码）
        # 但也允许无扩展名或未知扩展名的纯文本，用 chardet 探测
        detected = chardet.detect(raw[:4096]) if ext not in SUPPORTED_EXT else None
        if detected and (detected.get("encoding") is None or detected.get("confidence", 0) < 0.5):
            continue
        encoding = detected["encoding"] if detected and detected.get("encoding") else "utf-8"
        try:
            text = raw.decode(encoding, errors="replace")
        except Exception:
            try:
                text = raw.decode("utf-8", errors="replace")
            except UnicodeError:
                continue
        texts.append(f"=== {f.filename} ===\n{text[:20000]}")

    if not texts:
        raise HTTPException(400, "未能读取任何有效文档，请上传文本格式文件（.md/.txt/.json 等）")

    return "\n\n".join(texts)[:MAX_TOTAL_CHARS]


async def analyze(files, model):
    combined = await _combined_text(files)
    prompt = f"""请根据以下文档内容，提取并生成一个软件项目的基础信息。

文档内容：
{combined}

请以纯 JSON 格式返回，包含以下字段（如文档未提及则留空字符串）：
{{
  "name": "项目名称（简短有力，建议英文或中文均可）",
  "description": "项目描述（100-300字，说明项目目标、核心功能、应用场景）",
  "tech_stack": "技术栈（逗号分隔，如 Python, FastAPI, React, PostgreSQL）",
  "core_features": ["核心功能点1", "核心功能点2", "核心功能点3"],
  "target_users": "目标用户群体",
  "project_type": "项目类型（如 Web应用/移动端/API服务/桌面应用/数据分析/其他）"
}}"""

    try:
        result = await model.chat_json(
            [{"role": "user", "content": prompt}],
            temperature=0.3,
            max_tokens=2048,
        )
    except Exception as e:
        logger.error("LLM 分析文档失败: %s", e)
        raise HTTPException(500, f"AI 分析失败: {str(e)}")

    if not isinstance(result, dict):
        raise HTTPException(500, "AI 返回格式异常，请重试")

    return {
        "name": result.get("name", ""),
        "description": result.get("description", ""),
        "tech_stack": result.get("tech_stack", ""),
        "core_features": result.get("core_features", []),
        "target_users": result.get("target_users", ""),
        "project_type": result.get("project_type", ""),
        "doc_count": len(files),
    }


def _design_path(name):
    if not name or PureWindowsPath(name).name != name or name in {".", ".."} or ":" in name or "\x00" in name:
        raise HTTPException(400, "设计文档必须使用单个文件名")
    return f"docs/Design/{name}"


async def import_design_files(git_manager, project_id, files, *, policy):
    saved = {}
    for f in files:
        raw = await f.read()
        if not raw:
            continue
        # 以 UTF-8 解码（文本文件），失败则 latin-1 兜底
        try:
            content = raw.decode("utf-8", errors="replace")
        except Exception:
            content = raw.decode("latin-1", errors="replace")
        # 写入 docs/Design/{原始文件名}
        dest_path = _design_path(f.filename)
        saved[dest_path] = content

    if not saved:
        raise HTTPException(400, "没有可写入的文件")

    delivery = await git_manager.deliver(project_id, saved, "docs: 导入设计文档", author="AI Dev System", policy=policy)
    return {"saved": list(saved), "commit": delivery["commit_hash"], "push_success": delivery["pushed"],
            "count": len(saved)}
