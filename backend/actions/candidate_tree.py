"""A temporary view of proposed text files and their local browser dependencies."""
from html.parser import HTMLParser
import posixpath
import re
import tempfile
import hashlib
import json
from pathlib import Path
from urllib.parse import unquote, urlsplit


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "script" and a.get("src"):
            self.links.append(a["src"])
        if tag == "link" and a.get("rel") == "stylesheet" and a.get("href"):
            self.links.append(a["href"])


# Consume comments and quoted text as tokens; examples inside a comment/string
# are not imports. Only explicit local module specifiers enter the dependency tree.
_JS_TOKENS = re.compile(r"""//[^\r\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\s*\(\s*)['"](?P<ref>\.{1,2}/[^'"]+)['"]""")


def candidate_path(key):
    key = str(key).replace("\\", "/")
    if (not key or key.startswith("/") or ":" in key or
            any(p.lower() in ("", ".", "..", ".git") or p.lower().startswith(".env") for p in key.split("/"))):
        raise ValueError(f"非法候选文件路径：{key}")
    return key


def delivery_scope(context):
    keys = ("project_id", "ticket_id", "ticket_title", "ticket_description", "repo_path")
    return hashlib.sha256(json.dumps([context.get(k) for k in keys], ensure_ascii=False).encode()).hexdigest()


def recheckable_candidate(context):
    """Retry a rejected entry-dependency check with this ticket's own last output."""
    prev = context.get("_rejected_candidate") or {}
    st = prev.get("self_test") or {}
    files = prev.get("files") or {}
    dev = prev.get("dev_result") or {}
    if (prev.get("status") != "development_failed" or not files or files != dev.get("files") or
            st.get("passed") is not False or str(dev.get("notes", "")).startswith("[降级]") or
            {c.get("name") for c in st.get("checks", []) if not c.get("passed")} != {"入口依赖"}):
        return None
    if prev.get("candidate_scope") != delivery_scope(context):
        # Legacy failed runs had no scope. Only allow the original empty-source
        # workspace, never replay old candidates over an existing implementation.
        if prev.get("candidate_scope") or context.get("existing_code") or not context.get("repo_path"):
            return None
    try:
        with tempfile.TemporaryDirectory(prefix="ads-dependency-recheck-") as tmp:
            if stage_candidates(Path(tmp), Path(context["repo_path"]), files):
                return None
    except (ValueError, TypeError, OSError):
        return None
    return {"status": "success", "files": dict(files), "dev_result": dev}


def stage_candidates(stage: Path, repo: Path, files):
    """Never write into repo. Only read local web entry dependencies, not a whole project."""
    repo = repo.resolve()
    def stage_existing(key):
        src = repo / key
        if src.resolve() != src or not src.is_file() or src.stat().st_size > 16 * 1024 * 1024:
            return False
        out = stage / key
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(src.read_bytes())
        return True

    for key, content in files.items():
        dest = stage / candidate_path(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")
    entries = [k for k in files if k.lower().endswith(".html")]
    if not (stage / "index.html").exists() and stage_existing("index.html"):
        entries.append("index.html")
    missing = []
    visited = set()
    while entries:
        key = entries.pop()
        if key in visited:
            continue
        visited.add(key)
        if len(visited) > 512:
            raise ValueError("入口依赖文件超过 512 个")
        source = (stage / key).read_text(encoding="utf-8-sig")
        if key.lower().endswith(".html"):
            parser = _Links()
            parser.feed(source)
            refs = parser.links
        else:
            refs = [m["ref"] for m in _JS_TOKENS.finditer(source) if m["ref"]]
        for ref in refs:
            url = urlsplit(ref)
            if url.scheme or url.netloc or not url.path:
                continue
            name = unquote(url.path)
            path = candidate_path(posixpath.normpath(name.lstrip("/") if name.startswith("/") else
                                                posixpath.join(posixpath.dirname(key), name)))
            allowed = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".css", ".json", ".vue", ".svelte"}
            if Path(path).suffix and Path(path).suffix.lower() not in allowed:
                continue
            choices = [path] if Path(path).suffix else [path + s for s in (".js", ".ts", "/index.js", "/index.ts")]
            for choice in choices:
                if (stage / choice).is_file() or stage_existing(choice):
                    if Path(choice).suffix in {".js", ".cjs", ".mjs", ".ts", ".jsx", ".tsx"}:
                        entries.append(choice)
                    break
            else:
                missing.append(f"{key} → {path}")
    return missing
