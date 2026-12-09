"""按同一口径对比 R1 重构前后的 API 和编排器 SQL，并列出全库工单状态写入位置。"""
import argparse
import ast
import io
import json
from pathlib import Path
import re
import subprocess
import zipfile

from code_metrics import owned_python, ticket_write


def sql_sites(source):
    # 与方案附录一致：SQL 开头、字面量长度 10–200；不把 f-string 的静态片段当作完整查询。
    strings = []
    tree = ast.parse(source)
    fragments = {id(part) for item in ast.walk(tree) if isinstance(item,ast.JoinedStr) for part in item.values}
    for node in ast.walk(tree):
        if id(node) not in fragments and isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value.strip()
            if 10 <= len(text) <= 200 and re.match(r"^(?:SELECT|UPDATE|INSERT INTO|DELETE FROM)\b", text, re.I):
                strings.append(" ".join(text.split()))
    return strings


def counts(sources):
    buckets = {"api": [], "orchestrator": []}
    for name, body in sources:
        key = "orchestrator" if name == "backend/orchestrator.py" else "api"
        buckets[key].extend(sql_sites(body))
    return {key:{"occurrences":len(val),"distinct":len(set(val))} for key,val in buckets.items()}


def report(root, revision):
    archive = subprocess.check_output(["git","archive","--format=zip",revision,"backend/api","backend/orchestrator.py"],cwd=root)
    with zipfile.ZipFile(io.BytesIO(archive)) as baseline:
        before = counts((n,baseline.read(n).decode("utf-8-sig")) for n in baseline.namelist() if n.endswith(".py"))
    backend = root / "backend"
    paths = [backend / "orchestrator.py", *(backend/"api").rglob("*.py")]
    current = counts((p.relative_to(root).as_posix(),p.read_text(encoding="utf-8-sig")) for p in paths)
    sites = []
    for path in owned_python(root,include_dev_scripts=False):
        for node in ast.walk(ast.parse((backend/path).read_text(encoding="utf-8-sig"))):
            if isinstance(node,ast.Call) and (kind := ticket_write(node)):
                sites.append({"kind":kind,"file":path.as_posix(),"line":node.lineno})
    return {"baseline":revision,"before":before,"current":current,"ticket_updates":sites}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline",default="d1f478a",help="结果处理器拆分之前的 Git 版本")
    args=parser.parse_args()
    print(json.dumps(report(Path(__file__).resolve().parents[1],args.baseline),indent=2))
