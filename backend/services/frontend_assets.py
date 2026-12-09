"""按本地资源的内容给 SPA 首页加版本，保留 FileResponse 的 Range 行为。"""
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Lock


_LOCAL = re.compile(rb'((?:(?:src|href)=|"(?:ads/[\w/-]+|/static/[\w./-]+)":\s*)"/static/([\w./-]+\.(?:m?js|css)))(?:\?v=[\w.-]+)?(")')
_lock = Lock()
_cache_dir = None


@lru_cache(maxsize=256)
def _asset_hash(path, stamp, size):
    return sha256(path.read_bytes()).hexdigest()[:16].encode("ascii")


def versioned_index(index: Path) -> Path:
    """产物只写进进程自己的临时目录，同一版本并发请求共用不可变快照。"""
    root = index.parent.resolve()
    template = index.read_bytes()

    def version(match):
        path = (root / match[2].decode("ascii")).resolve()
        if not path.is_relative_to(root):
            return match[0]
        try:
            st = path.stat()
            digest = _asset_hash(path, st.st_mtime_ns, st.st_size)
        except (FileNotFoundError, IsADirectoryError):
            return match[0]
        return match[1] + b"?v=" + digest + match[3]

    rendered = _LOCAL.sub(version, template)
    if rendered == template:
        return index
    global _cache_dir
    with _lock:
        if _cache_dir is None:
            _cache_dir = TemporaryDirectory(prefix="ads-index-")
        path = Path(_cache_dir.name) / (sha256(rendered).hexdigest() + ".html")
        if not path.exists():
            path.write_bytes(rendered)
        return path
