"""度量重构方案 §6 的静态指标。只读 Git 工作区，不导入业务代码。"""
from __future__ import annotations

import argparse
import ast
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import check_layers

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "backend" / "metrics_baseline.json"
EXCLUDED = ("tests/", "skills/marketplace/", "skills/packs/", "skills/use_skills/",
            "config_packs/", "tools/", "projects/", "scripts/dev/")
DB_METHODS = {"fetch_one", "fetch_all", "execute", "insert", "update", "delete"}
# JS 中静态出现的带引号属性及模板插值；不把 el.onclick 或查询 'onclick=' 的代码算作模板。
TEMPLATE_CLICK = re.compile(r"""(?<![\w.$-])onclick\s*=\s*(?=["'](?!\s*[);,])|\$\{)""", re.I)


class InlineClicks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.count = 0

    def handle_starttag(self, tag, attrs):
        self.count += sum(name == "onclick" for name, _ in attrs)


def count_clicks(path, source):
    if path.suffix == ".html":
        parser = InlineClicks()
        parser.feed(source)
        parser.close()
        return parser.count
    return len(TEMPLATE_CLICK.findall(source))
TICKET_UPDATE = re.compile(r"\bupdate\s+tickets\s+set\s+(.*?)(?:\bwhere\b|;|$)", re.I | re.S)


def git_files(root, *patterns):
    output = subprocess.check_output(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z", "--", *patterns], cwd=root)
    return sorted({Path(os.fsdecode(name)) for name in output.split(b"\0") if name
                   and (root / os.fsdecode(name)).is_file()})


def owned_python(root, *, include_dev_scripts):
    paths = []
    for path in git_files(root, "backend/*.py"):
        rel = path.relative_to("backend")
        if rel.as_posix().startswith(EXCLUDED):
            continue
        if not include_dev_scripts and rel.parent == Path(".") and rel.name.startswith("_"):
            continue
        paths.append(rel)
    if not paths:
        raise ValueError("没有找到自有后端源码，请在项目的 Git 工作副本中运行")
    return paths


def empty_broad_handler(node):
    if not isinstance(node, ast.ExceptHandler):
        return False
    types = node.type.elts if isinstance(node.type, ast.Tuple) else [node.type]
    broad = any(t is None or (isinstance(t, ast.Name) and t.id in {"Exception", "BaseException"}) for t in types)
    return broad and all(isinstance(stmt, (ast.Pass, ast.Continue)) for stmt in node.body)


def ticket_write(call):
    """已知数据表的物理更新点。动态 payload 单列，不能把未识别等同于无状态变更。"""
    if not isinstance(call.func, ast.Attribute) or not call.args:
        return None
    first = call.args[0]
    if call.func.attr == "update" and isinstance(first, ast.Constant) and first.value == "tickets":
        values = call.args[1] if len(call.args) > 1 else next(
            (k.value for k in call.keywords if k.arg == "data"), None)
        if not isinstance(values, ast.Dict):
            return "dynamic"
        if any(isinstance(key, ast.Constant) and key.value == "status" for key in values.keys):
            return "status"
        if any(not isinstance(key, ast.Constant) for key in values.keys):
            return "dynamic"
    if call.func.attr in ("execute", "executemany", "executescript"):
        if isinstance(first, ast.JoinedStr):
            sql = "".join(p.value if isinstance(p, ast.Constant) else "?" for p in first.values)
        elif isinstance(first, ast.Constant) and isinstance(first.value, str):
            sql = first.value
        else:
            return None
        for assignment in TICKET_UPDATE.findall(sql):
            if re.search(r"(?:^|,)\s*status\s*=", assignment, re.I):
                return "status"
            if assignment.strip().startswith("?"):
                return "dynamic"
    return None


def direct_db_calls(tree):
    """Count explicit access to the database singleton, including imported aliases."""
    objects = {"db"}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "database":
            objects.update(alias.asname or alias.name for alias in node.names if alias.name == "db")
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute) or node.func.attr not in DB_METHODS:
            continue
        obj = node.func.value
        if isinstance(obj, ast.Name) and obj.id in objects:
            yield node
        elif isinstance(obj, ast.Attribute) and obj.attr == "db":
            # Includes runtime contexts (ctx.db), as well as database.db and its module aliases.
            yield node


def measure_python(root, paths):
    longest = max_file = long_functions = api_calls = silent = 0
    writes = {"status": 0, "dynamic": 0}
    for path in paths:
        source = (root / "backend" / path).read_text(encoding="utf-8-sig")
        dev_script = path.parent == Path(".") and path.name.startswith("_")
        max_file = max(max_file, len(source.splitlines()))
        tree = ast.parse(source, filename=str(path))
        if path.parts[0] == "api":
            api_calls += sum(1 for _ in direct_db_calls(tree))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                size = node.end_lineno - node.lineno + 1
                longest = max(longest, size)
                long_functions += size > 200
            elif isinstance(node, ast.Call) and not dev_script:
                kind = ticket_write(node)
                if kind:
                    writes[kind] += 1
            elif empty_broad_handler(node):
                silent += 1
    return dict(max_python_lines=max_file, max_function_lines=longest, functions_over_200=long_functions,
                api_db_calls=api_calls, empty_broad_handlers=silent, literal_ticket_status_updates=writes["status"],
                dynamic_ticket_updates=writes["dynamic"])


def measure(root):
    stats = measure_python(root, owned_python(root, include_dev_scripts=True))
    js_size = clicks = 0
    for path in git_files(root, "frontend/*.js", "frontend/*.mjs", "frontend/*.html"):
        if path.parts[1] == "vendor":
            continue
        source = (root / path).read_text(encoding="utf-8-sig")
        if path.suffix in (".js", ".mjs"):
            js_size = max(js_size, len(source.splitlines()))
        clicks += count_clicks(path, source)
    config = check_layers.load_config(root / "backend" / "layers.toml")
    # 独立子模块是否检出不应改变本仓库的基线。常规 DAG 守卫仍可扫描整个工作目录。
    files = (root / p for p in git_files(root, "backend/*.py"))
    layers = check_layers.run_check(config, config["exceptions"]["phase"], root, files=files)
    if layers["stats"]["parse_errors"]:
        raise ValueError("分层守卫有无法解析的模块，不能生成完整度量")
    stats.update(max_js_lines=js_size, inline_onclick=clicks,
                 unclassified_modules=layers["stats"]["unclassified_modules"],
                 direction_violations=layers["violation_counts"].get("DIRECTION", 0),
                 delayed_imports_per_10000=round(10000 * layers["stats"]["delayed_ratio"]))
    return stats


def regressions(before, after):
    if before.keys() != after.keys():
        raise ValueError("基线和当前指标名称不一致，请显式审查口径变更")
    return [f"{key}: {before[key]} -> {after[key]}" for key in sorted(after) if after[key] > before[key]]


def previous_baseline(rev):
    if not re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", rev):
        raise ValueError("比较版本必须为完整的 Git 提交 SHA")
    if set(rev) == {"0"}:
        return None  # 新分支没有上一提交
    name = BASELINE.relative_to(ROOT).as_posix()
    exists = subprocess.check_output(["git", "ls-tree", "--name-only", rev, "--", name], cwd=ROOT)
    if not exists:
        return None  # 首次引入该门禁
    return json.loads(subprocess.check_output(["git", "show", f"{rev}:{name}"], cwd=ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="对照仓库基线检查上限")
    mode.add_argument("--write-baseline", action="store_true", help="按当前指标创建或收紧上限")
    parser.add_argument("--previous-rev", help="CI 的合并目标或上次推送 SHA，检查提交没有调宽上限")
    args = parser.parse_args()
    stats = measure(ROOT)
    print(json.dumps(stats, indent=2, sort_keys=True))
    if args.check or (args.write_baseline and BASELINE.exists()):
        limits = json.loads(BASELINE.read_text(encoding="utf-8"))
        issues = regressions(limits, stats)
        if args.previous_rev:
            previous = previous_baseline(args.previous_rev)
            if previous is not None:
                issues.extend(regressions(previous, limits))
        if issues:
            print("指标超出基线：\n" + "\n".join(issues), file=sys.stderr)
            return 1
        if args.check and limits != stats:
            print("指标已改善，请运行 --write-baseline 收紧上限并一并提交。", file=sys.stderr)
            return 1
    if args.write_baseline:
        BASELINE.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
