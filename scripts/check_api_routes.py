"""Guard the API and its collaborators: short handlers, repository-owned SQL."""
import ast
from pathlib import Path
import re
import sys

from code_metrics import ROOT, direct_db_calls, owned_python

ROUTE_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace",
                 "websocket", "websocket_route", "api_route"}
SQL = re.compile(r"^\s*(?:SELECT\s+.+?\s+FROM\s+|INSERT\s+(?:OR\s+\w+\s+)?INTO\s+|"
                 r"UPDATE\s+[\w\[\]\".]+\s+SET\s+|DELETE\s+FROM\s+|CREATE\s+TABLE\s+|WITH\s+(?:RECURSIVE\s+)?\w+\s+AS\s*\()", re.I | re.S)


def inspect_source(source, filename):
    tree = ast.parse(source, filename=filename)
    issues = [f"{filename}:{n.lineno}: use a repository for direct DB access" for n in direct_db_calls(tree)]
    count = maximum = 0
    # Docstrings describe contracts; only executable strings count as SQL.
    docs = {id(node.body[0]) for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and node.body and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant) and isinstance(node.body[0].value.value, str)}
    def scan(node):
        nonlocal count, maximum
        if id(node) in docs:
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
            isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in ROUTE_METHODS
            for d in node.decorator_list
        ):
            size = node.end_lineno - node.lineno + 1
            count += 1
            maximum = max(maximum, size)
            if size > 40:
                issues.append(f"{filename}:{node.lineno}: {node.name} has {size} lines (limit 40)")
        if isinstance(node, ast.JoinedStr):
            text = "".join(v.value if isinstance(v, ast.Constant) else "?" for v in node.values)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value
        else:
            text = ""
        if SQL.match(text):
            issues.append(f"{filename}:{node.lineno}: move SQL to a repository")
            return
        for child in ast.iter_child_nodes(node):
            scan(child)
    scan(tree)
    return count, maximum, issues


def main():
    total = longest = 0
    issues = []
    for path in owned_python(ROOT, include_dev_scripts=False):
        if path.parts[0] not in {"api", "services", "orchestration", "app_runtime"} and path not in {Path("main.py"), Path("orchestrator.py")}:
            continue
        n, size, findings = inspect_source((ROOT / "backend" / path).read_text(encoding="utf-8-sig"), str(path))
        total += n
        longest = max(longest, size)
        issues.extend(findings)
    print(f"API handlers: {total}, maximum lines: {longest}, violations: {len(issues)}")
    for issue in issues:
        print(issue, file=sys.stderr)
    return int(bool(issues))


if __name__ == "__main__":
    raise SystemExit(main())
