"""Antigravity CLI print-mode NDJSON input and per-turn output."""
import json
import re
from uuid import uuid4

from llm.cli.stream_parser import normalize_cli_usage

P4_READ_COMMANDS = ("p4 info", "p4 opened ...", "p4 diff -du ...")


def agy_project_prompt(prompt: str) -> str:
    info, opened, diff = P4_READ_COMMANDS
    return (
        "<ads_cli_tools>\n"
        "For project file discovery, call the ADS MCP tool find_project_files with a filename glob "
        "and, if known, a project-relative starting directory. Do not use a shell to list or search files. "
        "For Animation Blueprints, search with a filename glob like ABP_*.uasset, narrowing by directory "
        "or by character name. A located .uasset is a binary package; do not claim to have read its graph "
        "unless an Unreal tool actually returned it.\n"
        "If the user asks to inspect local Perforce changes, use the project working directory. "
        f"Run `{opened}` to list opened files with their changelists, "
        f"`{diff}` only if a diff is needed, and `{info}` only to check the workspace. "
        "Run each command as written in a separate tool call. Do not add arguments, chain commands, "
        "or use pipes or redirection.\n"
        "</ads_cli_tools>\n\n" + prompt
    )


def encode_agy_prompt(prompt: str) -> bytes:
    frame = {"event": "user", "message": {"role": "user", "content": [
        {"type": "text", "text": prompt},
    ]}}
    return (json.dumps(frame, ensure_ascii=False) + "\n").encode("utf-8")


def _tokens(raw):
    if not isinstance(raw, dict):
        return None
    return normalize_cli_usage({"usage": {**raw, "cache_read_input_tokens": raw.get("cache_read_tokens")}})


def agy_resume_missing(text: str, session_id: str) -> bool:
    return bool(session_id and re.search(r'conversation "[^"]+" not found', text, re.I))


class AgyStreamParser:
    def __init__(self, resume_session_id):
        self.resume_session_id = resume_session_id
        self.run_id = uuid4().hex
        self.step_usage = {}
        self.tool_starts = set()
        self.tool_finished = set()

    def parse(self, line, text_so_far):
        try:
            frame = json.loads(line)
        except json.JSONDecodeError:
            return None
        if not isinstance(frame, dict):
            return None

        kind = frame.get("event")
        if kind == "init":
            session = frame.get("conversation_id")
            if isinstance(session, str) and session:
                return [("session_id", session)], None
        elif kind == "step_update" and isinstance(step := frame.get(kind), dict):
            if step.get("state") == "DONE" and isinstance(step.get("step_index"), int):
                if usage := _tokens(step.get("usage")):
                    self.step_usage[step["step_index"]] = usage
            delta = step.get("text_delta")
            if step.get("step_type") == "agent_response" and isinstance(delta, str) and delta:
                return [("text", delta)], None
            if step.get("step_type") == "tool":
                return self._tool_events(step), None
        elif kind == "result" and isinstance(result := frame.get(kind), dict):
            return self._result(result, text_so_far)
        return [], None

    def _tool_events(self, step):
        index, state, info = step.get("step_index"), step.get("state"), step.get("tool_info")
        if (not isinstance(index, int) or state not in ("ACTIVE", "DONE", "ERROR", "CANCELLED", "CANCELED")
                or not isinstance(info, dict) or index in self.tool_finished):
            return []
        name = info.get("name") or step.get("tool_name")
        if not isinstance(name, str) or not name:
            return []
        events = []
        tool_id = f"agy-{self.run_id}-{index}"
        if index not in self.tool_starts:
            self.tool_starts.add(index)
            params = info.get("parameters")
            events.append(("tool_start", {"tool_use_id": tool_id, "name": name,
                                          "input": params if isinstance(params, dict) else {}}))
        if state != "ACTIVE":
            self.tool_finished.add(index)
            output = info.get("output")
            if not isinstance(output, str):
                output = json.dumps(output, ensure_ascii=False) if output is not None else ""
            result = {"tool_use_id": tool_id, "result": output[:50000]}
            if state != "DONE":
                result.update(success=False, result=result["result"] or "agy 工具未执行成功，命令可能被拒绝或取消。")
            events.append(("tool_result", result))
        return events

    def _result(self, result, text_so_far):
        # result.usage is cumulative across resumed turns; DONE steps describe this turn.
        if self.resume_session_id:
            usage = {key: sum(step[key] for step in self.step_usage.values())
                     for key in ("input_tokens", "output_tokens")} if self.step_usage else None
        else:
            usage = _tokens(result.get("usage"))
        if result.get("status") == "SUCCESS":
            response = result.get("response")
            if isinstance(response, str) and response.startswith(text_so_far) and len(response) > len(text_so_far):
                return [("text", response[len(text_so_far):])], usage
        else:
            error = result.get("error")
            error = error if isinstance(error, str) and error else "未知错误"
            if agy_resume_missing(error, self.resume_session_id):
                return [("resume_failed", self.resume_session_id)], usage
            if not text_so_far:
                return [("text", f"[CLI错误] {error[:300]}")], usage
        return [], usage
