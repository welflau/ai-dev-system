"""No-build H5 projects: run a JS parser and the same real browser used for Vite output."""
import os
import json
from pathlib import Path
import shutil
import time

from actions.base import ActionResult


def static_scripts(root):
    if not (root / "index.html").is_file() or (root / "tsconfig.json").exists():
        return None
    manifest = root / "package.json"
    if manifest.exists():
        try:
            cfg = json.loads(manifest.read_text(encoding="utf-8-sig"))
            if not isinstance(cfg, dict) or "build" in (cfg.get("scripts") or {}) or any(
                pkg in (cfg.get(key) or {}) for key in ("dependencies", "devDependencies")
                for pkg in ("vite", "typescript", "webpack", "parcel", "rollup")):
                return None
        except (OSError, ValueError):
            return None
    scripts = []
    for directory, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("dist", "node_modules", "build")]
        for filename in files:
            p = Path(directory) / filename
            if p.suffix in (".ts", ".tsx", ".jsx"):
                return None
            if p.suffix in (".js", ".mjs", ".cjs") and p.resolve() == p.absolute():
                scripts.append(p)
    return sorted(scripts)


async def check_scripts(root, scripts, trace, run):
    node = shutil.which("node")
    if not node:
        return ActionResult(success=False, message="静态 JS 检查需要 Node.js")
    started = time.monotonic()
    rid = ""
    for script in scripts:
        cmd = [node, "--check", str(script.relative_to(root))]
        code, raw, rid = await run(cmd, root, 15, tool="node:check", trace=trace)
        if code:
            return ActionResult(success=False, data={"status": "typecheck_failed", "validation": "javascript_syntax", "task_id": rid,
                "errors": [{"file":cmd[-1], "msg":raw[-500:]}]}, message="JavaScript 语法错误：" + cmd[-1])
    return ActionResult(data={"status":"success", "validation":"javascript_syntax", "checked":len(scripts),
                              "duration_ms":round((time.monotonic()-started)*1000), "exit_code":0 if scripts else None,
                              "task_id":rid, "command":"node --check" if scripts else None},
                        message=f"无需构建的 H5：{len(scripts)} 个 JS 文件通过语法检查；内联脚本由浏览器执行验证")
