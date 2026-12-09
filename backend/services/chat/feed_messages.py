"""LLM 会话在汇总和详情中共享展示协议，两者的篇幅限制和工具步骤来源不同。"""
import json


_HINT_KEYS = {
    "shell": "command", "grep": "pattern", "glob": "pattern", "read_files": "paths",
    "read_local_file": "path", "web_search": "query", "fetch_url": "url", "git_read_file": "path",
    "git_log": "branch", "search_knowledge": "query", "ue_call": "function", "list_directory": "path",
    "save_memory": "title",
}


def json_field(value, default):
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return default
    return parsed if isinstance(parsed, type(default)) else default


def display_text(content):
    if not isinstance(content, list):
        return "" if content is None else str(content)
    parts = []
    for block in content:
        if not isinstance(block, dict):
            parts.append(str(block))
        elif block.get("type") == "text":
            parts.append(block.get("text", ""))
        elif block.get("type") == "tool_use":
            parts.append(f"[tool: {block.get('name', '?')}(…)]")
        elif block.get("type") == "tool_result":
            parts.append("[tool_result] " + display_text(block.get("content", "")))
        else:
            parts.append(str(block))
    return "\n".join(p for p in parts if p)


def _messages_and_blocks(messages):
    prompt, thinking, calls, results = "", "", [], []
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        content = msg.get("content", "")
        blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
        if msg.get("role") == "user":
            prompt = display_text(content) or prompt
            results.extend(b for b in blocks if b.get("type") == "tool_result")
        elif msg.get("role") == "assistant":
            for block in blocks:
                if block.get("type") == "thinking":
                    thinking = (block.get("thinking") or block.get("text") or "")[:5000]
                elif block.get("type") == "tool_use":
                    calls.append(block)
    return prompt, thinking, calls, results


def _embedded_steps(calls, results):
    steps, by_id = [], {}
    for block in calls:
        tool = block.get("name", "")
        hint = (block.get("input") or {}).get(_HINT_KEYS.get(tool), "")
        if isinstance(hint, list):
            hint = ", ".join(str(v) for v in hint[:3])
        step = {"tool": tool, "args_hint": str(hint)[:120] if hint else ""}
        steps.append(step)
        by_id[block.get("id", "")] = step
    for block in results:
        step = by_id.get(block.get("tool_use_id", ""))
        if step is not None:
            value = block.get("content", "")
            if isinstance(value, list):
                value = " ".join(b.get("text", "") for b in value if isinstance(b, dict))
            step["summary"] = str(value)[:150]
    return steps


def react_step(row):
    d = json_field(row["detail"], {})
    return {"tool": d.get("tool") or d.get("tool_name") or row["action"],
            "summary": d.get("output_summary") or d.get("summary") or d.get("message") or "",
            "args_hint": d.get("input_summary") or d.get("args_hint") or "",
            "duration_ms": d.get("duration_ms") or 0}


def conversation_pair(row, *, preview, react_steps=(), verified_steps=False):
    prompt, thinking, calls, results = _messages_and_blocks(json_field(row["messages"], []))
    steps = json_field(row["tools_json"], []) or (_embedded_steps(calls, results) if preview or verified_steps else react_steps)
    text = row["response"] or ""
    common = {key: row[key] for key in ("agent_type", "action", "created_at")}
    common["is_agent"] = True
    if preview:
        common["type"] = "conversation"
        text, thinking, steps = text[:4000], thinking[:1200], steps[:15]
    user = {**common, "id": row["id"], "role": "user",
            "content": prompt[:500] or f"[{row['agent_type']} / {row['action']}]"}
    assistant = {**common, **{k: row[k] for k in ("model", "input_tokens", "output_tokens", "duration_ms", "status")},
                 "id": row["id"] + "_resp", "role": "assistant", "content": text,
                 "thinking_steps": steps or None, "thinking_text": thinking or None}
    return user, assistant
