"""工具事件的参数提示、摘要和确认卡片。"""
import json as _json
from typing import Dict, Optional

# args_hint 取值 key 映射（与 _ChatToolExecutor._emit_thinking 保持一致）
_ARGS_HINT_KEY: Dict[str, str] = {
    "search_knowledge": "query", "search_ticket_history": "query",
    "fetch_url": "url", "git_read_file": "path",
    "get_requirement_pipeline": "requirement_id",
    "get_ticket_status": "ticket_id", "get_requirement_logs": "requirement_id",
    "git_log": "branch", "git_switch_branch": "branch",
    "generate_document": "filename", "confirm_save_doc": "filename",
    "confirm_requirement": "title", "confirm_bug": "title",
    "confirm_project": "name", "confirm_direct_ticket": "title",
    "generate_video": "prompt",
    "load_skill": "skill_id", "read_local_file": "path", "ue_call": "command",
    "glob": "pattern", "grep": "pattern", "list_directory": "path",
    "shell": "command", "web_search": "query",
    "Bash": "command", "bash": "command", "Shell": "command",
    "run_command": "command", "execute_command": "command", "exec_command": "cmd",
    "save_memory": "title", "read_files": "paths",
    "browse_marketplace": "dir_name", "install_project_skill": "dir_name",
    # CLI / 内置写读工具（必须带上完整路径，避免对话里只剩裸文件名）
    "Write": "path", "Edit": "path", "Read": "path",
    "write_file": "path", "edit_file": "path", "create_file": "path",
    "read_file": "path",
}

_FILE_PATH_KEYS = ("path", "file_path", "filePath", "file", "filename")


def _extract_args_hint(tool_name: str, tool_input: dict) -> str:
    if not isinstance(tool_input, dict):
        return ""
    key = _ARGS_HINT_KEY.get(tool_name)
    if not key:
        short = tool_name.split("__")[-1] if "__" in tool_name else tool_name
        key = _ARGS_HINT_KEY.get(short)
    val = tool_input.get(key, "") if key else ""
    if not val and key in ("command", "cmd"):
        val = tool_input.get("command") or tool_input.get("cmd") or ""
    if isinstance(val, list):
        val = ", ".join(str(v) for v in val[:5])
    if not val:
        for k in _FILE_PATH_KEYS:
            if tool_input.get(k):
                key = key or k
                val = tool_input[k]
                break
        if not val and isinstance(tool_input.get("paths"), list) and tool_input["paths"]:
            key = "paths"
            val = ", ".join(str(v) for v in tool_input["paths"][:5])
    if not val:
        return ""
    return f"({key}: {str(val)[:150]})" if key else str(val)[:150]


def _paths_from_tool_input(tool_input: dict) -> list:
    """从工具入参提取文件路径列表（用于对话落库）。"""
    if not isinstance(tool_input, dict):
        return []
    out = []
    for k in _FILE_PATH_KEYS:
        v = tool_input.get(k)
        if isinstance(v, str) and v.strip():
            out.append(v.strip())
    paths = tool_input.get("paths")
    if isinstance(paths, list):
        out.extend(str(p).strip() for p in paths if p)
    return out


def _format_result_summary(tool_name: str, result_text: str) -> str:
    """J-2: 按工具类型结构化格式化摘要，替代粗暴的 120 字截断。"""
    if not result_text:
        return ""

    # 尝试解析 JSON
    try:
        data = _json.loads(result_text)
    except Exception:
        # 非 JSON：取前 80 字符
        return result_text[:80].replace("\n", " ")

    try:
        # ── 文件读取类 ────────────────────────────────────────────────────────
        if tool_name in ("read_files", "read_local_file"):
            if isinstance(data, dict):
                files = data.get("files") or {}
                if files:
                    total_lines = sum(
                        len(str(v).splitlines()) for v in files.values()
                    )
                    names = "、".join(list(files.keys())[:2])
                    suffix = f" 等{len(files)}个" if len(files) > 2 else ""
                    return f"{names}{suffix} · {total_lines} 行"
                # read_local_file → {"content": "..."}
                content = str(data.get("content", ""))
                return f"{len(content.splitlines())} 行"
            return result_text[:80].replace("\n", " ")

        # ── 搜索/grep 类 ──────────────────────────────────────────────────────
        if tool_name == "grep":
            if isinstance(data, list):
                n = len(data)
                first = data[0] if data else {}
                loc = f"{first.get('path','')}:{first.get('line','')}" if first else ""
                return f"{n} 处匹配" + (f" · {loc}" if loc else "")
            return result_text[:80]

        if tool_name in ("glob", "list_directory"):
            if isinstance(data, list):
                return f"{len(data)} 个文件"
            if isinstance(data, dict) and "files" in data:
                return f"{len(data['files'])} 个文件"
            return result_text[:80]

        # ── 命令执行 ──────────────────────────────────────────────────────────
        if tool_name == "shell":
            if isinstance(data, dict):
                code = data.get("exit_code", "?")
                out  = str(data.get("stdout", "") or data.get("output", ""))
                lines = len(out.splitlines())
                return f"exit {code} · 输出 {lines} 行"
            return result_text[:80]

        # ── 知识库 / 历史 / 网络搜索 ─────────────────────────────────────────
        if tool_name in ("search_knowledge", "search_ticket_history", "web_search"):
            # web_search 返回 {"type": "web_search_result", "results": [...], "query": "..."}
            if isinstance(data, dict) and data.get("type") == "web_search_result":
                results = data.get("results") or []
                query   = data.get("query", "")
                n = len(results)
                if n == 0:
                    return f"未找到结果 · 查询：{query[:30]}"
                first_title = (results[0].get("title") or "")[:30]
                return f"{n} 条结果 · {first_title}" if first_title else f"{n} 条结果"
            if isinstance(data, list):
                n = len(data)
                first_title = ""
                if data and isinstance(data[0], dict):
                    first_title = (data[0].get("title") or data[0].get("name") or "")[:20]
                return f"{n} 条结果" + (f" · {first_title}" if first_title else "")
            return result_text[:80]

        # ── 记忆 ──────────────────────────────────────────────────────────────
        if tool_name == "get_memory":
            if isinstance(data, list):
                return f"{len(data)} 条记忆"
            if isinstance(data, dict) and "memories" in data:
                return f"{len(data['memories'])} 条记忆"

        if tool_name == "save_memory":
            if isinstance(data, dict):
                return data.get("message") or "已保存"

        # ── 需求 / BUG 确认 ──────────────────────────────────────────────────
        if tool_name in ("confirm_requirement", "confirm_bug"):
            if isinstance(data, dict):
                return data.get("title") or data.get("message") or "已识别"

        # ── 通用 dict：取 message 字段 ───────────────────────────────────────
        if isinstance(data, dict):
            msg = data.get("message") or data.get("summary") or data.get("result")
            if msg:
                return str(msg)[:80]

        # ── 通用 list：条数 ─────────────────────────────────────────────────
        if isinstance(data, list):
            return f"{len(data)} 条"

    except Exception:
        pass

    # 兜底
    return result_text[:80].replace("\n", " ")


def _normalize_trait_list(raw) -> list:
    if isinstance(raw, list):
        return [str(t).strip() for t in raw if str(t).strip()]
    if isinstance(raw, str):
        return [t.strip() for t in raw.replace("，", ",").split(",") if t.strip()]
    return []


def _synthesize_confirm_action(
    tool_name: str, tool_input: dict, result_text: str = "",
) -> Optional[dict]:
    """从 confirm_* 工具名+入参合成前端确认卡 action（CLI/MCP 路径兜底）。"""
    short = tool_name.rsplit("__", 1)[-1] if "__" in (tool_name or "") else (tool_name or "")
    if short not in (
        "confirm_requirement", "confirm_bug",
        "confirm_direct_ticket", "confirm_requirements_batch",
        "confirm_project",
    ):
        return None
    try:
        parsed = _json.loads(result_text) if isinstance(result_text, str) and result_text.strip().startswith("{") else {}
    except Exception:
        parsed = {}
    if isinstance(parsed, dict) and (parsed.get("status") == "error" or parsed.get("error")):
        return None
    inp = tool_input if isinstance(tool_input, dict) else {}
    if short == "confirm_requirement":
        title = (inp.get("title") or "").strip()
        if not title:
            return None
        pri = inp.get("priority") or "medium"
        if pri not in ("critical", "high", "medium", "low"):
            pri = "medium"
        return {
            "type": "confirm_requirement",
            "title": title,
            "description": (inp.get("description") or "").strip(),
            "priority": pri,
        }
    if short == "confirm_bug":
        title = (inp.get("title") or "").strip()
        if not title:
            return None
        pri = inp.get("priority") or "high"
        if pri not in ("critical", "high", "medium", "low"):
            pri = "high"
        return {
            "type": "confirm_bug",
            "title": title,
            "description": (inp.get("description") or "").strip(),
            "priority": pri,
            "requirement_id": inp.get("requirement_id") or "",
        }
    if short == "confirm_direct_ticket":
        title = (inp.get("title") or "").strip()
        if not title:
            return None
        return {
            "type": "confirm_direct_ticket",
            "title": title,
            "description": (inp.get("description") or "").strip(),
            "ticket_type": inp.get("type") or inp.get("ticket_type") or "feature",
            "start_from": inp.get("start_from") or "pending",
        }
    if short == "confirm_requirements_batch":
        reqs = inp.get("requirements") or []
        if not isinstance(reqs, list) or len(reqs) < 1:
            return None
        return {
            "type": "confirm_requirements_batch",
            "requirements": reqs,
            "summary": (inp.get("summary") or "").strip(),
        }
    if short == "confirm_project":
        if isinstance(parsed, dict):
            nested = parsed.get("action")
            if isinstance(nested, dict) and nested.get("type") == "confirm_project":
                return nested
            if parsed.get("type") == "confirm_project":
                return parsed
        name = (inp.get("name") or "").strip()
        local_path = (inp.get("local_path") or "").strip()
        traits = _normalize_trait_list(inp.get("traits"))
        if not name and not local_path:
            return None
        if not local_path and not traits:
            return None
        return {
            "type": "confirm_project",
            "name": name,
            "git_remote_url": (inp.get("git_remote_url") or "").strip(),
            "description": (inp.get("description") or "").strip(),
            "tech_stack": (inp.get("tech_stack") or "").strip(),
            "local_repo_path": (inp.get("local_repo_path") or local_path or "").strip(),
            "traits": traits,
            "preset_id": (inp.get("preset_id") or "").strip() or None,
            "mode": (inp.get("mode") or "auto").strip() or "auto",
            "extra_paths": [],
        }
    return None
