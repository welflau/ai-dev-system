"""UE 构建输出：实时消息带构建 ID，临时缓冲限制内存，完整日志保留所有已收行。"""
import json
import logging
import shutil
from collections import deque
from pathlib import Path
from tempfile import NamedTemporaryFile, SpooledTemporaryFile

from repositories import build_logs, ci_builds
from utils import now_iso

logger = logging.getLogger(__name__)
TOPICS = {
    "ubt_compile": "ue_compile_log", "playtest": "ue_playtest_log",
    "package_client": "ue_package_log", "package_server": "ue_package_log",
    "take_screenshot": "ue_screenshot_log",
}
FLUSH_WORDS = ("[cmd]", "cmd:", "error", "warning", "result", "started", "[screenshot]", "[ubt]", "[playtest]")


class BuildOutput:
    def __init__(self, stream, store, events, project_id, build_id, build_type):
        self.stream, self.store, self.events = stream, store, events
        self.project_id, self.build_id = project_id, build_id
        self.topic = TOPICS.get(build_type, "ci_build_log")
        self.tail = deque(maxlen=400)
        self.count = 0

    @classmethod
    def buffer(cls):
        return SpooledTemporaryFile(max_size=256 * 1024, mode="w+t", encoding="utf-8", errors="replace")

    async def line(self, line):
        self.stream.write(line + "\n")
        self.tail.append(line[-8192:])
        self.count += 1
        if self.count % 10 == 0 or any(word in line.lower() for word in FLUSH_WORDS):
            try:
                if not await ci_builds.update_running(self.store, self.project_id, self.build_id,
                                                      {"raw_output_tail": self.last_lines()}):
                    return
            except Exception:
                logger.warning("构建 %s 保存输出尾部失败", self.build_id, exc_info=True)
        try:
            await self.events.publish_to_project(self.project_id, self.topic, {"build_id": self.build_id, "line": line})
        except Exception:
            logger.warning("构建 %s 实时输出推送失败", self.build_id, exc_info=True)

    def last_lines(self):
        return "\n".join(self.tail)[-8192:]

    def save_log(self, fallback):
        if not self.count and not fallback:
            return None
        if Path(self.build_id).name != self.build_id or self.build_id in ("", ".", ".."):
            raise ValueError("构建 ID 无效")
        temp = None
        try:
            build_logs.LOG_ROOT.mkdir(parents=True, exist_ok=True)
            dest = build_logs.LOG_ROOT / (self.build_id + ".log")
            with NamedTemporaryFile(dir=dest.parent, delete=False, mode="w", encoding="utf-8", errors="replace") as out:
                temp = Path(out.name)
                if self.count:
                    self.stream.seek(0)
                    shutil.copyfileobj(self.stream, out)
                else:
                    out.write(fallback)
            temp.replace(dest)
            return str(dest)
        except OSError:
            logger.warning("构建 %s 完整日志保存失败", self.build_id, exc_info=True)
            return None
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)


def outcome(result, build_type, output):
    data = result.data or {}
    passed = data.get("status") == "success"
    step = {"step": build_type, "passed": passed}
    if build_type == "playtest":
        step["v"] = "v2"
    if build_type == "take_screenshot":
        step["screenshots"] = data.get("screenshots") or []
    head = str(data.get("raw_head") or "")[:2048]
    tail = str(data.get("raw_tail") or data.get("partial_output") or output.last_lines())[-8192:]
    if len(tail) == 8192 and "\n" in tail:
        tail = tail.split("\n", 1)[1]
    brief = []
    for error in (data.get("errors") or [])[:3]:
        if isinstance(error, dict):
            name = str(error.get("file") or "?").replace("\\", "/").rsplit("/", 1)[-1]
            brief.append(f"{name}:{error.get('line', '?')} {error.get('code', '')} {str(error.get('msg') or '')[:80]}")
        else:
            brief.append(str(error)[:100])
    message = "; ".join(brief) or ("" if passed else getattr(result, "message", "") or
                                  f"status={data.get('status')} exit={data.get('exit_code')}")
    return {
        "status": "success" if passed else "failed", "completed_at": now_iso(),
        "build_log": json.dumps([step], ensure_ascii=False), "error_message": message[:500] or None,
        "raw_output_tail": ((head + "\n...\n" + tail) if head and tail else head or tail) or None,
        "log_file_path": output.save_log((data.get("raw_head") or "") + (data.get("raw_tail") or data.get("partial_output") or "")),
    }
