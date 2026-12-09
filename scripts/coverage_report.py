"""输出仅含自有业务代码的 coverage.py JSON，并报告 R0 指定的三个入口。"""
import argparse
import ast
from contextlib import chdir
import json
from pathlib import Path

from coverage import Coverage

from code_metrics import ROOT, owned_python

WATCH = (("orchestrator.py", "TicketOrchestrator._handle_agent_result"),
         ("orchestrator.py", "TicketOrchestrator.process_ticket"),
         ("llm/cli/invocation.py", "CliInvocationMixin._call_cli_stream"))
CLI_COMPONENTS = ("llm/cli/stream_parser.py", "llm/cli/reader.py", "llm/cli/runner.py", "llm/cli/ticket_feed.py")


def format_row(name, summary):
    covered, total = summary["covered_lines"], summary["num_statements"]
    return f"| {name} | {covered} / {total} | {100 * covered / total:.2f}% |"


def function_summary(cov, filename, qualified):
    """按方案的 def 到 end_lineno 口径，包括流式入口内的 reader 和队列协程。"""
    cls, name = qualified.split(".")
    module = ast.parse(Path(filename).read_text(encoding="utf-8-sig"))
    owner, = [n for n in module.body if isinstance(n, ast.ClassDef) and n.name == cls]
    method, = [n for n in owner.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name]
    # relative_files 在 Windows 用反斜杠存键；coverage.py 不会统一传入的相对路径。
    _, statements, _, missing, _ = cov.analysis2(str(Path(filename)))
    included = {n for n in statements if method.lineno <= n <= method.end_lineno}
    return {"num_statements": len(included), "covered_lines": len(included.difference(missing))}


def generate(root, destination):
    backend = root / "backend"
    paths = owned_python(root, include_dev_scripts=False)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with chdir(backend):
        cov = Coverage(config_file=".coveragerc")
        cov.load()
        if not cov.get_data().measured_files():
            raise ValueError("未找到测试覆盖率数据，请先在 backend/ 下运行 pytest --cov")
        # 显式传文件名，未导入过的业务模块（包括没有 __init__.py 的目录）也进入分母。
        cov.json_report(morfs=[str(path) for path in paths], outfile=str(destination))
        watched = [format_row(f"`{name}`", function_summary(cov, filename, name)) for filename, name in WATCH]
    report = json.loads(destination.read_text(encoding="utf-8"))
    files = {Path(name).as_posix(): item for name, item in report["files"].items()}
    if set(files) != {p.as_posix() for p in paths}:
        raise ValueError("覆盖率报告中的文件与自有源码清单不一致")
    rows = ["| 范围 | 已覆盖 / 可执行语句 | 语句覆盖率 |", "|---|---:|---:|",
            format_row(f"自有后端（{len(paths)} 个文件）", report["totals"])]
    components = [format_row(f"`{path}`", files[path]["summary"]) for path in CLI_COMPONENTS]
    return "\n".join(rows + watched + components)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="写入带文件/函数明细的 JSON")
    args = parser.parse_args()
    print(generate(ROOT, args.output.resolve()))
