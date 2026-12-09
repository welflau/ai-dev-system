"""用 Git 的 NUL 分隔输出读取提交历史；文件名可含空格、制表符和换行。"""

from itertools import groupby


def _statuses(raw):
    fields = iter(raw.rstrip("\0").split("\0"))
    files = {}
    for status in fields:
        old = next(fields, None)
        if not status or old is None:
            break
        kind = status[0]
        path = next(fields, None) if kind in ("R", "C") else old
        if not path:
            break
        files[path] = {"path": path, "status": kind}
        if kind in ("R", "C"):
            files[path]["old_path"] = old
    return files


def _counts(files, raw):
    fields = iter(raw.rstrip("\0").split("\0"))
    for record in fields:
        parts = record.split("\t", 2)
        if len(parts) != 3:
            continue
        added, removed, path = parts
        if not path:  # -z 模式的 rename/copy：空路径之后分别是来源、目标。
            old, path = next(fields, None), next(fields, None)
            if old is None or not path:
                break
        entry = files.setdefault(path, {"path": path, "status": "M"})
        entry["binary"] = (added, removed) == ("-", "-")
        try:
            entry["additions"], entry["deletions"] = int(added), int(removed)
        except ValueError:
            entry["additions"] = entry["deletions"] = 0


def _git_quote(path, quote_non_ascii):
    # Git 总会转义控制字符；core.quotePath 的两种设置都要和 -z 的原始路径配对。
    escapes = {
        7: r"\a",
        8: r"\b",
        9: r"\t",
        10: r"\n",
        11: r"\v",
        12: r"\f",
        13: r"\r",
        34: r"\"",
        92: r"\\",
    }
    raw = path.encode("utf-8")
    escaped = b"".join(
        escapes[n].encode()
        if n in escapes
        else ("\\%03o" % n).encode()
        if n < 32 or n == 127 or (quote_non_ascii and n >= 128)
        else bytes([n])
        for n in raw
    )
    return '"' + escaped.decode() + '"' if escaped != raw else path


def _patches(files, raw):
    headers = {}
    for path, item in files.items():
        for quote in (False, True):
            old = _git_quote("a/" + item.get("old_path", path), quote)
            new = _git_quote("b/" + path, quote)
            headers[f"diff --git {old} {new}"] = path
    path = None
    for is_header, lines in groupby(
        raw.split("\n"), key=lambda s: s.startswith("diff --git ")
    ):
        if is_header:
            for header in lines:
                path = headers.get(header)
                if path is not None:
                    files[path]["patch"] = header
        elif path is not None:
            files[path]["patch"] += "\n" + "\n".join(lines)


async def commit(run_git, repo, revision):
    async def show(*options, preserve=False):
        rc, out, _ = await run_git(
            repo,
            "show",
            *options,
            "--end-of-options",
            revision,
            "--",
            preserve_stdout=preserve,
        )
        return out if not rc else ""

    parts = (await show("-s", "--format=%H%n%h%n%an%n%ae%n%ai%n%s%n%b")).split("\n", 6)
    if len(parts) < 6:
        return None
    # 分支或 HEAD 在四条命令之间可能会移动；后续三份证据固定在已解析的提交上。
    revision = parts[0]
    result = dict(
        zip(("sha", "short_sha", "author", "email", "date", "subject"), parts[:6])
    )
    result["body"] = parts[6] if len(parts) > 6 else ""
    files = _statuses(await show("--name-status", "-z", "--format=", preserve=True))
    _counts(files, await show("--numstat", "-z", "--format=", preserve=True))
    _patches(
        files,
        await show(
            "--no-ext-diff",
            "--no-textconv",
            "--no-color",
            "--src-prefix=a/",
            "--dst-prefix=b/",
            "--format=",
            preserve=True,
        ),
    )
    for item in files.values():
        for key, default in (
            ("patch", ""),
            ("additions", 0),
            ("deletions", 0),
            ("binary", False),
        ):
            item.setdefault(key, default)
    result["files"] = list(files.values())
    return result


async def log(run_git, repo, limit):
    rc, out, _ = await run_git(
        repo,
        "log",
        f"--max-count={limit}",
        "--format=%H%x00%h%x00%an%x00%ae%x00%ai%x00%s",
    )
    if rc:
        return []
    keys = ("hash", "short_hash", "author", "email", "date", "message")
    return [
        dict(zip(keys, parts))
        for line in out.split("\n")
        if len(parts := line.split("\0", 5)) == 6
    ]
