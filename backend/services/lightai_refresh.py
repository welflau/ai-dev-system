"""Translate a local helper's completion into public progress events."""
import asyncio
import json
import sys
from pathlib import Path


def locate(home):
    for client in (".codebuddy", ".workbuddy", ".claude"):
        helper = home / client / "skills/lightai-skill/scripts/refresh_key.py"
        if helper.is_file():
            return helper
    return None


def _event(kind, **fields):
    return "data: " + json.dumps({"type": kind, **fields}) + "\n\n"


async def _run(args: list):
    # 始终用 exec（不走 shell），避免 URL 中的 & 被 cmd.exe 截断
    return await asyncio.create_subprocess_exec(
        sys.executable, *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )


def _apply(settings, base_dir, new_key):
    settings.LIGHTAI_API_KEY = new_key
    env_path = base_dir / ".env"
    env_lines = {}
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env_lines[k.strip()] = v.strip()
    env_lines["LIGHTAI_API_KEY"] = new_key
    env_path.write_text(
        "\n".join(f"{k}={v}" for k, v in env_lines.items()) + "\n",
        encoding="utf-8",
    )


async def stream(skill_refresh, community_url, settings, base_dir):
    if skill_refresh is None:
        yield _event("error", text="lightai-skill 未安装，找不到 refresh_key.py")
        return
    try:
        # The helper's stdout may contain credential material or private URLs.
        # Expose fixed progress text only; configuration stays on the server.
        if community_url:
            add = await _run([str(skill_refresh), "--add-url", community_url])
            async for _ in add.stdout:
                pass
            await add.wait()
            yield _event("line", text="已处理社区 URL")
        yield _event("start")
        proc = await _run([str(skill_refresh)])
        new_key = ""
        async for raw in proc.stdout:
            line = raw.decode("utf-8", errors="replace").rstrip()
            if line.startswith(("UPDATED:", "NO_CHANGE:")):
                new_key = line.split(":", 1)[1].strip()
        await proc.wait()
        if proc.returncode:
            yield _event("error", text=f"刷新失败 (exit={proc.returncode})")
            return
        if not new_key:
            try:
                data = json.loads((skill_refresh.parent / "env.json").read_text(encoding="utf-8"))
                new_key = data.get("LIGHTAI_API_KEY", "")
            except (OSError, ValueError, TypeError, AttributeError):
                new_key = ""
        if new_key:
            _apply(settings, base_dir, new_key)
            yield _event("done")
        else:
            yield _event("error", text="未取得刷新结果")
    except Exception as exc:
        yield _event("error", text=f"刷新失败 ({type(exc).__name__})")
