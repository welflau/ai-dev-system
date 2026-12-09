"""只读取对应构建实际生成的日志。过期或无效的路径由 API 回退到库内尾部。"""
from pathlib import Path

LOG_ROOT = Path(__file__).resolve().parents[1] / "data" / "build_logs"


async def lookup(store, project_id, build_id):
    return await store.fetch_one("SELECT log_file_path,raw_output_tail FROM ci_builds WHERE project_id=? AND id=?", (project_id,build_id))


def read(build_id, stored):
    try:
        root = LOG_ROOT.resolve()
        path = Path(stored).resolve()
        if path.parent != root or path.name != build_id + ".log":
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError, RuntimeError):
        return None
