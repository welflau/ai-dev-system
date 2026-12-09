"""Antigravity's bidirectional protocol for project chat and scoped ADS tools."""
import json
from uuid import uuid4

from agy_project_files_mcp import PROJECT_FILES_SERVER, project_files_command
from llm.cli.agy import P4_READ_COMMANDS, agy_project_prompt
from llm.cli.reader import _records
from llm.cli.stream_parser import normalize_cli_usage


_FIND = f"mcp_{PROJECT_FILES_SERVER}_find_project_files"


def _file_server(cwd):
    command, *args = project_files_command(cwd)
    return {"name": PROJECT_FILES_SERVER, "command": command, "args": args, "env": []}


class AcpError(Exception):
    pass


class ProjectTurn:
    def __init__(self, proc, queue, output, cwd):
        self.proc, self.queue, self.output, self.cwd = proc, queue, output, cwd
        self.lines = _records(proc.stdout)
        self.run_id = uuid4().hex
        self.session_id = None
        self.started = set()
        self.finished = set()
        self.denied = set()

    async def send(self, **frame):
        self.proc.stdin.write((json.dumps({"jsonrpc": "2.0", **frame}) + "\n").encode())
        await self.proc.stdin.drain()

    async def permission(self, frame):
        params = frame.get("params") or {}
        tool = params.get("toolCall") or {}
        name = tool.get("name")
        raw = tool.get("rawInput") or tool.get("args") or {}
        allowed = False
        if name == "run_command" and isinstance(raw, dict):
            allowed = (raw.get("CommandLine") in P4_READ_COMMANDS and not raw.get("RunAsync")
                       and raw.keys() <= {"CommandLine", "Cwd", "WorkingDirectory", "RunAsync", "WaitMsBeforeAsync", "toolSummary"}
                       and all(raw.get(key) in (None, "", ".", self.cwd) for key in ("Cwd", "WorkingDirectory")))
        elif name == _FIND:
            allowed = True
        allowed = bool(self.session_id and params.get("sessionId") == self.session_id and allowed)
        if not allowed:
            self.denied.add(tool.get("toolCallId"))
        kind = "allow_once" if allowed else "reject_once"
        option = next((entry["optionId"] for entry in params.get("options", []) if entry.get("kind") == kind), None)
        outcome = {"outcome": "selected", "optionId": option} if option else {"outcome": "cancelled"}
        await self.send(id=frame["id"], result={"outcome": outcome})

    def update(self, update):
        kind = update.get("sessionUpdate")
        if kind in ("agent_message_chunk", "agent_thought_chunk"):
            chunk = update.get("content", {}).get("text")
            if isinstance(chunk, str) and chunk:
                if kind == "agent_message_chunk":
                    self.output.text += chunk
                self.queue.put_nowait(("text" if kind == "agent_message_chunk" else "thinking", chunk))
            return
        if kind not in ("tool_call", "tool_call_update") or not (call := update.get("toolCallId")):
            return
        if call in self.finished:
            return
        tid = f"agy-{self.run_id}-{call}"
        if call not in self.started:
            self.started.add(call)
            name = update.get("name") or update.get("title") or "tool"
            raw = update.get("rawInput") or update.get("args")
            self.queue.put_nowait(("tool_start", {"tool_use_id": tid, "name": "glob" if name == _FIND else name,
                                                   "input": raw if isinstance(raw, dict) else {}}))
        if update.get("status") not in ("completed", "failed", "cancelled"):
            return
        self.finished.add(call)
        raw = update.get("rawOutput") or update.get("content") or ""
        text = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
        success = update["status"] == "completed" and call not in self.denied
        if isinstance(raw, dict) and raw.get("exit_code") not in (None, 0):
            success = False
        if call in self.denied:
            text = "本次项目会话未授权此工具或命令。"
        self.queue.put_nowait(("tool_result", {"tool_use_id": tid, "result": text[:50000], "success": success}))

    async def request(self, ident, method, params, *, stream=False):
        await self.send(id=ident, method=method, params=params)
        async for line in self.lines:
            try:
                frame = json.loads(line)
            except ValueError:
                continue
            if frame.get("method") == "session/update":
                if stream and frame.get("params", {}).get("sessionId") == self.session_id:
                    self.update(frame["params"]["update"])
            elif "id" in frame and frame.get("method") == "session/request_permission":
                await self.permission(frame)
            elif "id" in frame and "method" in frame:
                await self.send(id=frame["id"], error={"code": -32601, "message": "Client method not supported"})
            elif frame.get("id") == ident:
                if "error" in frame:
                    raise AcpError(frame["error"].get("message", "ACP 请求失败"))
                return frame.get("result") or {}
        raise AcpError("agy 提前关闭了项目工具连接")


async def read_project_turn(proc, queue, output, cwd, prompt, resume, model):
    turn = ProjectTurn(proc, queue, output, cwd)
    try:
        await turn.request(1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}})
        setup = {"cwd": cwd, "mcpServers": [_file_server(cwd)]}
        try:
            session = await (turn.request(2, "session/resume", {**setup, "sessionId": resume})
                             if resume else turn.request(2, "session/new", setup))
        except AcpError as exc:
            if resume and ("failed to read session" in str(exc).lower() or "not found" in str(exc).lower()):
                queue.put_nowait(("resume_failed", resume))
                return
            raise
        sid = turn.session_id = session["sessionId"]
        queue.put_nowait(("session_id", sid))
        if model:
            await turn.request(3, "session/set_model", {"sessionId": sid, "modelId": model})
        result = await turn.request(4, "session/prompt", {"sessionId": sid,
            "prompt": [{"type": "text", "text": agy_project_prompt(prompt)}]}, stream=True)
        if isinstance(usage := result.get("usage"), dict):
            # ACP reports total input separately from its cached-input breakdown.
            output.usage = normalize_cli_usage({"usage": {
                "input_tokens": usage.get("inputTokens"), "output_tokens": usage.get("outputTokens"),
            }}) or output.usage
        if not output.text:
            output.text = ("[CLI错误] agy 的项目会话拒绝了未授权的命令。文件搜索可使用 ADS 的只读搜索工具。"
                           if turn.denied else "[CLI错误] agy 未返回回复。")
            queue.put_nowait(("text", output.text))
    except (AcpError, OSError, KeyError, TypeError) as exc:
        if not output.text:
            output.text = f"[CLI错误] agy 项目连接失败：{str(exc)[:225]}"
            queue.put_nowait(("text", output.text))
    finally:
        proc.stdin.close()
        queue.put_nowait(None)
