"""核对 ADS 正在提供的是当前工单源码的生产构建，而不是仓库里残留的 dist。"""
import argparse
import hashlib
import subprocess
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.request import urlopen


class ModuleEntry(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script" and attrs.get("type") == "module" and attrs.get("src"):
            self.scripts.append(attrs["src"])


def verify(repo, url):
    with tempfile.TemporaryDirectory(prefix="ads-vite-verification-") as tmp:
        subprocess.run(["node", str(repo / "node_modules/vite/bin/vite.js"), "build",
                        "--outDir", tmp], cwd=repo, check=True)
        out = Path(tmp)
        built = (out / "index.html").read_bytes()
        with urlopen(url, timeout=10) as r:
            assert r.read() == built, "当前预览的 HTML 与刚构建的入口不一致"
        entry = ModuleEntry()
        entry.feed(built.decode("utf-8"))
        assert entry.scripts, "没有 Vite 模块入口"
        base = urljoin(url, "./")
        for script in entry.scripts:
            assert urljoin(url, script).startswith(base), f"入口模块不在试玩子路径下：{script}"
        checked = []
        for path in sorted(out.rglob("*")):
            if not path.is_file() or path.suffix in (".map", ".html"):
                continue
            name = path.relative_to(out).as_posix()
            with urlopen(urljoin(base, name), timeout=15) as r:
                assert r.read() == path.read_bytes(), f"预览产物与重新构建不一致：{name}"
            checked.append(name)
        assert all(urlsplit(s).path.removeprefix("./") in checked for s in entry.scripts)
        print(f"最新构建与 ADS 预览一致：HTML 及 {len(checked)} 个资源。"
              f" 入口 SHA-256: {hashlib.sha256(built).hexdigest()[:16]}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--url", required=True)
    args = parser.parse_args()
    verify(args.repo.resolve(), args.url)
