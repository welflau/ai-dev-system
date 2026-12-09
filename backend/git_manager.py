"""
AI 自动开发系统 - Git 仓库管理器
封装项目级 Git 操作：初始化、文件写入、提交、推送
"""
from pathlib import Path as _P
from pathlib import PurePosixPath
from pathlib import PureWindowsPath
import shutil
import subprocess
import asyncio
import logging
import os
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from datetime import datetime

from config import BASE_DIR
from app_runtime.background_commands import run_background
from repositories import git_history
from git_policy import DeliveryConflict

logger = logging.getLogger("git")

# ── git 命令超时 ────────────────────────────────────────────────────────
# 分两档：本地操作卡两分钟就是病了；网络操作（大仓 push/clone）三五分钟正常。
_GIT_TIMEOUT = 120
_GIT_TIMEOUT_NETWORK = 600
_GIT_NETWORK_VERBS = {"push", "pull", "fetch", "clone", "ls-remote", "submodule"}

# ── 噪音分类：纯读操作照样入库，但列表默认不显示 ─────────────────────────
_GIT_READ_VERBS = {
    "status", "rev-parse", "show", "log", "diff", "cat-file", "ls-files",
    "for-each-ref", "merge-base", "rev-list", "symbolic-ref", "describe",
    "config", "count-objects", "ls-tree", "blame",
}
# 这几个动词读写都有，得看第二个参数
_GIT_AMBIGUOUS_VERBS = {"add", "branch", "remote", "checkout", "tag", "stash"}


def _is_noise_git(cmd: List[str]) -> bool:
    """这条 git 命令是不是例行 plumbing（读操作）。"""
    if len(cmd) < 2:
        return True
    verb = cmd[1]
    if verb in _GIT_READ_VERBS:
        return True
    if verb in _GIT_AMBIGUOUS_VERBS:
        rest = [a for a in cmd[2:] if a]
        if not rest:
            # `git branch` / `git remote` / `git stash` 裸跑都是列表查询
            return verb in {"branch", "remote", "tag", "stash"}
        nxt = rest[0]
        # -v / --list / --show-current 这类是查询；带实参的是写
        return nxt.startswith("-") and nxt not in {"-b", "-B", "-d", "-D", "-m", "-A", "-u", "--all"}
    return False


def _destructive_git_reason(verb: str, args: tuple) -> Optional[str]:
    """判断 git 命令是否破坏性（删除/丢弃数据）。

    返回原因字符串表示应拦截；返回 None 表示可执行。
    破坏性定义：会删除未跟踪文件 / 丢弃提交 / 丢弃工作区未提交修改 / 丢 stash。
    """
    if verb == "clean":
        return "git clean 会删除未跟踪文件"
    if verb == "reset":
        if any(a == "--hard" for a in args):
            return "git reset --hard 会丢弃提交与工作区修改"
        return None
    if verb == "rm":
        if "--cached" not in args:
            return "git rm 会删除工作区文件"
        return None
    if verb == "checkout":
        # checkout . / checkout -- <path> / checkout <ref> -- <path> 会丢弃工作区修改
        if "--" in args or "." in args:
            return "git checkout . / -- <path> 会丢弃工作区未提交修改"
        return None
    if verb == "stash":
        if any(a in ("drop", "clear") for a in args):
            return "git stash drop/clear 会丢弃暂存内容"
        return None
    return None


def classify_push_failure(
    stderr: str = "",
    *,
    blocked_main: bool = False,
    no_remote: bool = False,
    branch: str = "",
    remote: str = "",
) -> Dict[str, Any]:
    """把 git push 失败归成可执行的下一步，而不是「请自行排查」。"""
    branch = branch or "当前分支"
    remote = remote or "origin"
    if blocked_main:
        return {
            "reason": "blocked_main",
            "title": "未推送到远端（保护策略）",
            "summary": (
                f"代码已提交到本地「{branch}」。"
                "系统禁止 Agent 直接推送到 main/master，避免绕过合并流程。"
            ),
            "next_step": "本地提交已成功，流水线会继续。若要同步远端，点「推送到远端」。",
            "actions": [
                {"id": "push_now", "label": "推送到远端", "primary": True},
                {"id": "open_git", "label": "打开仓库设置"},
            ],
        }
    if no_remote:
        return {
            "reason": "no_remote",
            "title": "还没有配置远程仓库",
            "summary": "代码已提交到本地，但项目没有 origin，无法推送。",
            "next_step": "一键创建 GitHub 仓库并推送，或到仓库设置里填写已有地址。",
            "actions": [
                {"id": "create_github", "label": "创建 GitHub 仓库并推送", "primary": True},
                {"id": "open_git", "label": "填写仓库地址"},
            ],
        }
    err = (stderr or "").lower()
    if "repository not found" in err or ("not found" in err and "repositor" in err):
        return {
            "reason": "repo_missing",
            "title": "远端仓库不存在",
            "summary": f"远程「{remote}」指向的仓库不存在，或当前账号没有权限。",
            "next_step": "创建这个 GitHub 仓库后再推送，或改成一个已有仓库。",
            "detail": (stderr or "")[:240],
            "actions": [
                {"id": "create_github", "label": "创建仓库并重试推送", "primary": True},
                {"id": "open_git", "label": "修改远程地址"},
                {"id": "retry", "label": "重试推送"},
            ],
        }
    if any(k in err for k in (
        "authentication", "permission denied", "could not read username",
        "403", "401", "invalid credentials", "access denied",
    )):
        return {
            "reason": "auth",
            "title": "Git 认证失败",
            "summary": "没有权限推送到这个仓库。常见原因：未登录 gh、token 过期、没有写权限。",
            "next_step": "本机执行 gh auth login（或检查仓库写权限）后点重试。",
            "detail": (stderr or "")[:240],
            "actions": [
                {"id": "retry", "label": "我已登录，重试推送", "primary": True},
                {"id": "open_git", "label": "打开仓库设置"},
            ],
        }
    if any(k in err for k in ("non-fast-forward", "fetch first", "updates were rejected", "[rejected]")):
        return {
            "reason": "rejected",
            "title": "远端有更新，推送被拒绝",
            "summary": f"远端「{branch}」比本地新，需要先拉取再推送。",
            "next_step": "先拉取远端再推送。本地提交不会丢。",
            "detail": (stderr or "")[:240],
            "actions": [
                {"id": "pull_push", "label": "拉取后推送", "primary": True},
                {"id": "open_git", "label": "打开仓库设置"},
            ],
        }
    if any(k in err for k in (
        "could not resolve", "failed to connect", "timed out", "network",
        "connection refused", "unable to access",
    )):
        return {
            "reason": "network",
            "title": "网络连不上 Git 远端",
            "summary": "DNS 或网络不通，暂时无法推送。本地提交已保存。",
            "next_step": "检查网络后点重试。",
            "detail": (stderr or "")[:240],
            "actions": [{"id": "retry", "label": "重试推送", "primary": True}],
        }
    return {
        "reason": "unknown",
        "title": "Git 推送失败",
        "summary": "代码已提交到本地，但推送远端失败。",
        "next_step": "先重试；仍失败则创建远端仓库或检查权限。",
        "detail": (stderr or "")[:240],
        "actions": [
            {"id": "retry", "label": "重试推送", "primary": True},
            {"id": "create_github", "label": "创建 GitHub 仓库并推送"},
            {"id": "open_git", "label": "打开仓库设置"},
        ],
    }


async def _emit_git_error_hook(
    project_id: str | None,
    action: str,
    err: str,
    extra_input: Optional[Dict[str, Any]] = None,
    *,
    duration_ms: float = 0.0,
) -> None:
    """git 操作失败时通过 HookRegistry emit TOOL_ERROR，
    让 audit_log_hook / failure_library_hook / chat_alert_hook 统一处理。

    ticket_id 从 checkpoint 上下文里取（orchestrator.py:1535 已在工单级 set）。
    以前这里**只传 project_id**，实库后果是 `ToolError:git:commit_failed`
    2921 行 ticket_id 全为空——git 错误日志全成了工单孤儿，出事时根本回不到
    是哪张工单干的。
    """
    try:
        from hooks.registry import hook_registry
        from hooks.types import HookEvent, ToolHookContext
        ck = {}
        try:
            from checkpoint.context import get_checkpoint_context
            ck = get_checkpoint_context()
        except Exception:
            pass
        ctx = ToolHookContext(
            event=HookEvent.TOOL_ERROR,
            tool_name=f"git:{action}",
            input=dict(extra_input or {}),
            error=RuntimeError(err[:300]),
            duration_ms=duration_ms or None,
            project_id=project_id or ck.get("project_id"),
            ticket_id=ck.get("ticket_id"),
            agent_type="Git",
        )
        await hook_registry.emit(ctx)
    except Exception:
        pass


# 项目仓库根目录
PROJECTS_DIR = BASE_DIR / "projects"
PROJECTS_DIR.mkdir(exist_ok=True)


def safe_revert_path(raw):
    """允许仓库内的具体相对路径；不能把根目录、Git 元数据或通配表达式当做工单文件。"""
    if not isinstance(raw, str):
        return None
    text = raw.strip().replace(chr(92), "/")
    path = PurePosixPath(text)
    if (not path.parts or path.is_absolute() or PureWindowsPath(text).drive or ".." in path.parts
            or any(part.rstrip(" .").casefold() == ".git" or not part.rstrip(" .") for part in path.parts)
            or any(c in text for c in ":*?[]") or any(ord(c)<32 for c in text)):
        return None
    return path.as_posix()


def _revert_target(root, rel):
    root = root.resolve()
    target = root / rel
    resolved = target.resolve()
    if target != resolved or resolved == root or not resolved.is_relative_to(root):
        return None
    return resolved


class GitManager:
    """Git 仓库管理器"""

    # 项目仓库标准目录结构
    REPO_DIRS = [
        "src/api",
        "src/models",
        "src/services",
        "src/utils",
        "tests",
        "docs",
        "config",
        "build",
    ]

    def __init__(self):
        # 存储项目 ID 到自定义路径的映射
        self._custom_paths: Dict[str, str] = {}
        # 存储项目 ID 到默认 push remote 名的映射
        self._push_remotes: Dict[str, str] = {}
        # 最近一次 push 诊断（供编排器/API 展示下一步）
        self._last_push_status: Dict[str, Dict[str, Any]] = {}
        # 按仓库目录加互斥锁，防止后台 CI (develop_build) 与主干 Orchestrator 并发执行 git 写命令争抢 .git/index.lock
        self._cwd_locks: Dict[str, asyncio.Lock] = {}
        self._delivery_locks: Dict[str, asyncio.Lock] = {}

    def _get_cwd_lock(self, cwd: str) -> asyncio.Lock:
        norm = str(Path(cwd).resolve()).lower() if cwd else ""
        lock = self._cwd_locks.get(norm)
        if lock is None:
            lock = asyncio.Lock()
            self._cwd_locks[norm] = lock
        return lock

    def set_project_path(self, project_id: str, path: Optional[str]):
        """设置项目的自定义仓库路径"""
        if path is None:
            self._custom_paths.pop(project_id, None)
        else:
            self._custom_paths[project_id] = path

    def set_push_remote(self, project_id: str, remote_name: str):
        """设置项目的默认 push remote 名"""
        self._push_remotes[project_id] = remote_name

    def _repo_path(self, project_id: str) -> Path:
        """获取项目仓库路径（优先使用自定义路径）"""
        return Path(self._custom_paths.get(project_id, PROJECTS_DIR / project_id))

    async def _run_git(self, cwd: str, *args: str, allow_destructive: bool = False, preserve_stdout: bool = False) -> tuple:
        """执行 git 命令，返回 (returncode, stdout, stderr)。

        三件事一起做：超时、不阻塞事件循环、落 ticket_command_log。

        - **超时分两档**：`rev-parse` 卡 120s 已经是病，而大仓 push 三分钟属正常，
          一个值盖不住两种。
        - **必须 run_in_executor**：`subprocess.run(timeout=)` 是在调用线程里
          wait 的，而 `_run_git` 是 `async def`——不换线程的话事件循环照样被卡满
          整个超时时长，加超时的意义就打了折。
        - 超时返回 **124**（GNU timeout(1) 的约定）而不是 1：全库 ~65 个调用点
          遍布 `if rc != 0`，返 1 跟「正常失败」分不开，124 一眼能认。
        - **破坏性命令拦截**：clean / reset --hard / rm / checkout . -- <path> /
          stash drop|clear 默认直接拒绝（返回 rc=1），除非调用方显式
          allow_destructive=True（仅限 rollback / checkpoint 恢复 / CI 冲突解决
          这类用户明确意图的操作）。
        """
        cmd = ["git"] + list(args)
        verb = args[0] if args else ""

        # 破坏性命令拦截（2026-10-27 TestOGEngine 事故：git clean 误删源码）
        reason = _destructive_git_reason(verb, tuple(args))
        if reason is not None and not allow_destructive:
            rc, out, err = 1, "", f"破坏性 git 命令被拦截：{reason}"
            logger.warning("🚫 拦截破坏性 git 命令 [%s]: %s", " ".join(cmd), reason)
            await self._record_git_command(cmd, cwd, rc, out, err, "blocked", 0)
            return (rc, out, err)

        timeout = _GIT_TIMEOUT_NETWORK if verb in _GIT_NETWORK_VERBS else _GIT_TIMEOUT
        t0 = time.time()

        def _blocking():
            return run_background(
                cmd,
                cwd=cwd,
                capture_output=True,
                **({} if preserve_stdout else {"encoding": "utf-8", "errors": "replace"}),
                check=False,
                timeout=timeout,
            )

        status = "success"
        _MUTATING_VERBS = {
            "add", "commit", "checkout", "switch", "merge", "rebase",
            "clean", "reset", "stash", "pull", "push", "rm", "mv", "branch",
        }
        is_mutating = verb in _MUTATING_VERBS
        cwd_lock = self._get_cwd_lock(cwd) if is_mutating else None

        async def _exec_with_retry():
            nonlocal rc, out, err, status
            for attempt in range(4):
                try:
                    loop = asyncio.get_running_loop()
                    result = await loop.run_in_executor(None, _blocking)
                    rc = result.returncode
                    def decoded(value):
                        return value.decode("utf-8", "replace") if isinstance(value, bytes) else value or ""
                    out = decoded(result.stdout)
                    if not preserve_stdout:
                        out = out.strip()
                    err = decoded(result.stderr).strip()
                    if rc != 0:
                        status = "error"
                        if "index.lock" in err and attempt < 3:
                            lock_file = Path(cwd) / ".git" / "index.lock"
                            try:
                                if lock_file.is_file() and (time.time() - lock_file.stat().st_mtime) > 10:
                                    lock_file.unlink(missing_ok=True)
                                    logger.warning("🧹 自动清理陈旧 .git/index.lock: %s", lock_file)
                            except OSError:
                                pass
                            await asyncio.sleep(0.5 * (attempt + 1))
                            status = "success"
                            continue
                    break
                except subprocess.TimeoutExpired as te:
                    rc, status = 124, "timeout"
                    out = (te.output or "").strip() if isinstance(te.output, str) else ""
                    partial = (te.stderr or "").strip() if isinstance(te.stderr, str) else ""
                    err = f"git 超时（>{timeout}s）: {' '.join(cmd[:4])}"
                    if partial:
                        err += f"\n{partial}"
                    break
                except Exception as e:
                    rc, out, err, status = 1, "", str(e), "error"
                    break

        rc, out, err = 0, "", ""
        if cwd_lock is not None:
            async with cwd_lock:
                await _exec_with_retry()
        else:
            await _exec_with_retry()

        await self._record_git_command(cmd, cwd, rc, out, err, status,
                                       int((time.time() - t0) * 1000))
        return (rc, out, err)

    async def _record_git_command(self, cmd, cwd, rc, out, err, status, duration_ms):
        """把这条 git 命令记进 ticket_command_log。

        按**语义**过滤，不按调用过滤：`_run_git` 的动词分布以廉价读操作为主
        （remote 9 / rev-parse 8 / checkout 4 / branch 4，而 push 2 / commit 2），
        且一次逻辑 commit 要发三次 `_run_git`（add / status / commit）。一条一行
        会把面板淹掉，重演 `ticket_commands` 现在 22224 行低价值记录的老问题。

        所以读操作记成 `noise=1`——**照样入库，只是列表默认不显示**。为什么不
        干脆不记：诊断难恰恰难在「什么都没跑」和「跑了但没输出」分不开，
        `?include_noise=1` 正好回答这个问题。
        """
        try:
            from checkpoint.context import get_checkpoint_context
            from command_log import record_command
            ck = get_checkpoint_context()
            verb = cmd[1] if len(cmd) > 1 else ""
            output = out
            if err:
                output += ("\n\n[stderr]\n" if output else "") + err
            await record_command(
                source="git", tool=f"git:{verb}" if verb else "git",
                command=" ".join(cmd), cwd=str(cwd),
                exit_code=rc, status=status, duration_ms=duration_ms,
                output=output,
                # 纯读操作（show / rev-parse / status 等）探测文件存在性时 rc!=0 也是例行噪音，
                # 不该刷进后台任务面板
                noise=_is_noise_git(cmd) if verb in _GIT_READ_VERBS else (status == "success" and _is_noise_git(cmd)),
                ticket_id=ck.get("ticket_id") or "",
                requirement_id=ck.get("requirement_id") or "",
                project_id=ck.get("project_id") or "",
                agent_type=ck.get("agent_type") or "Git",
            )
        except Exception as e:
            logger.debug("git 命令记录失败（非致命）: %s", e)

    # ==================== 仓库初始化 ====================

    async def init_repo(self, project_id: str, project_name: str, description: str = "") -> str:
        """初始化项目 Git 仓库，创建标准目录结构"""
        repo_dir = self._repo_path(project_id)

        if repo_dir.exists():
            return str(repo_dir)

        repo_dir.mkdir(parents=True, exist_ok=True)

        # 创建标准目录
        for d in self.REPO_DIRS:
            (repo_dir / d).mkdir(parents=True, exist_ok=True)

        # 生成 README.md
        readme = f"""# {project_name}

{description or '由 AI 自动开发系统创建的项目'}

## 目录结构

```
src/         - 源代码
  api/       - API 接口
  models/    - 数据模型
  services/  - 业务逻辑
  utils/     - 工具函数
tests/       - 测试代码
docs/        - 文档
config/      - 配置文件
build/       - 构建产物 (Dockerfile, CI/CD 等)
```

## 由 AI 自动开发系统管理

此仓库中的代码和文档由 AI Agent 自动生成和维护。
"""
        (repo_dir / "README.md").write_text(readme, encoding="utf-8")

        # 生成 .gitignore
        gitignore = """# Python
__pycache__/
*.py[cod]
*.egg-info/
dist/
build/
.eggs/
*.egg
.venv/
venv/

# IDE
.idea/
.vscode/
*.swp
*.swo

# OS
.DS_Store
Thumbs.db

# Environment
.env
*.log
"""
        (repo_dir / ".gitignore").write_text(gitignore, encoding="utf-8")

        # git init + 初始提交
        await self._run_git(str(repo_dir), "init", "-b", "main")
        await self._run_git(str(repo_dir), "add", "--", "README.md", ".gitignore")
        await self._run_git(
            str(repo_dir), "commit", "-m",
            f"init: {project_name} - project initialized by AI Dev System",
            "--author", "AI Dev System <ai@dev-system.local>",
        )

        return str(repo_dir)

    # ==================== 文件操作 ====================

    async def write_file(self, project_id: str, file_path: str, content: str) -> str:
        """写入单个文件到仓库（相对路径）"""
        try:
            # P1 拆环：不再反向 import checkpoint.service，改经叶子模块
            # checkpoint.context 取同步钩子（注册见 checkpoint/service.py 末尾）。
            # 仍是写盘前同步 await，快照时序不变。
            from checkpoint.context import get_before_write_capture
            capture = get_before_write_capture()
            if capture is not None:
                await capture([file_path])
        except Exception:
            pass
        repo_dir = self._repo_path(project_id)
        target = repo_dir / file_path

        # 确保目录存在
        target.parent.mkdir(parents=True, exist_ok=True)

        # 写入文件
        target.write_text(content, encoding="utf-8")
        return str(target)

    async def write_files(self, project_id: str, files: Dict[str, str]) -> List[str]:
        """批量写入文件到仓库

        落盘前统一净化：LLM 偶尔把「一段解释 + ```围栏包着的代码」整个当成
        文件内容返回，原样写盘会产出无法编译的文件，而且下一轮它又被当成
        「原文件」喂回给 LLM，每次"修复"都在重新污染。见 content_sanitizer。
        """
        try:
            from content_sanitizer import sanitize_delivery_files
            files, _warnings = sanitize_delivery_files(files, source="git_write")
        except Exception as e:
            # 净化不该阻断交付：写原内容也比丢文件好
            logger.warning("落盘净化跳过: %s", e)

        try:
            # P1 拆环：同 write_file，经叶子模块取同步钩子，时序不变。
            from checkpoint.context import get_before_write_capture
            capture = get_before_write_capture()
            if capture is not None:
                await capture(list(files.keys()))
        except Exception:
            pass
        written = []
        for file_path, content in files.items():
            # 单文件路径已在批量 capture；避免重复拍快照：临时清 context 再写？ 
            # 更简单：直接写盘，跳过 write_file 的再次 capture
            repo_dir = self._repo_path(project_id)
            target = repo_dir / file_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            written.append(str(target))
        return written

    # ==================== Git 操作 ====================

    async def _delivery_status(self, project_id, paths):
        """以 literal pathspec 查指定文件；分批以兼容 Windows 命令行上限。"""
        root = str(self._repo_path(project_id))
        specs = [":(literal)" + self.delivery_path(project_id, p) for p in paths]
        rows = []
        while specs:
            size = 0
            n = 0
            for spec in specs:
                size += len(spec.encode("utf-8")) + 4
                if n and size > 16000:
                    break
                n += 1
            rc, out, err = await self._run_git(root, "status", "--porcelain=v1", "-z", "--no-renames",
                                                "-uall", "--", *specs[:n], preserve_stdout=True)
            if rc:
                raise DeliveryConflict(f"无法检查目标文件：{err}")
            rows.extend((entry[:2], entry[3:]) for entry in out.split("\0") if entry)
            specs = specs[n:]
        return rows

    async def commit(self, project_id: str, message: str, author: str = "AI Agent", *, paths) -> Optional[str]:
        """只提交给定文件。用 NUL 分隔的路径清单处理 UE 大批量产物和特殊文件名。"""
        import tempfile
        repo_dir = str(self._repo_path(project_id))
        changes = await self._delivery_status(project_id, paths)
        if not changes:
            return None
        # 新文件须在 index 有一个条目才能执行 commit --only。无需暂存其他文件或改写其 index 内容。
        with tempfile.TemporaryDirectory(prefix="ads-git-paths-") as temp:
            def specfile(name, names):
                manifest = Path(temp) / name
                manifest.write_bytes(b"".join(b":(literal)" + p.encode("utf-8") + b"\0" for p in names))
                return [f"--pathspec-from-file={manifest}", "--pathspec-file-nul"]
            new = [path for code, path in changes if code == "??"]
            if new:
                rc, _, err = await self._run_git(repo_dir, "add", "--intent-to-add", *specfile("new", new))
                if rc:
                    raise RuntimeError(f"无法登记新增产物：{err}")
            rc, out, err = await self._run_git(repo_dir, "commit", "--only", "-m", message,
                                               "--author", f"{author} <{author.lower().replace(' ', '-')}@ai-dev-system.local>",
                                               *specfile("commit", (p for _, p in changes)))
        if rc != 0:
            logger.error("git commit failed: %s", err)
            await _emit_git_error_hook(project_id, "commit_failed", err)
            raise RuntimeError(f"提交失败：{err or out}")

        # get commit hash
        rc, hash_out, _ = await self._run_git(repo_dir, "rev-parse", "--short", "HEAD")
        return hash_out if rc == 0 else None

    def get_last_push_status(self, project_id: str) -> Dict[str, Any]:
        return dict(self._last_push_status.get(project_id) or {})

    async def push(
        self,
        project_id: str,
        remote: str = None,
        branch: str = None,
        *,
        allow_protected: bool = False, protect_primary: bool = True,
    ) -> bool:
        """git push（仅在配置了远程仓库时执行，禁止 Agent 直接 push 到 main/master）

        allow_protected=True：用户点「推送到远端」时允许推 main/master。
        """
        # remote=None 时使用项目配置的 push remote，fallback "origin"
        if remote is None:
            remote = self._push_remotes.get(project_id, "origin")

        repo_dir = str(self._repo_path(project_id))

        async def _fail(status: Dict[str, Any]) -> bool:
            self._last_push_status[project_id] = status
            logger.warning("git push 失败 [%s]: %s", status.get("reason"), status.get("summary"))
            await _emit_git_error_hook(
                project_id,
                "push_failed",
                status.get("summary") or "git push 失败",
                extra_input={"diagnosis": status},
            )
            return False

        # check if remote exists
        rc, out, _ = await self._run_git(repo_dir, "remote")
        if rc != 0 or remote not in (out or ""):
            return await _fail(classify_push_failure(no_remote=True, remote=remote))

        # 自动检测当前分支名
        if not branch:
            rc, branch_out, _ = await self._run_git(repo_dir, "rev-parse", "--abbrev-ref", "HEAD")
            branch = branch_out if rc == 0 and branch_out else "main"

        if protect_primary and not allow_protected:
            _, remote_head, _ = await self._run_git(repo_dir, "symbolic-ref", f"refs/remotes/{remote}/HEAD")
            primary = remote_head.removeprefix(f"refs/remotes/{remote}/")
            if branch in ("main", "master", primary):
                return await _fail(classify_push_failure(blocked_main=True, branch=branch, remote=remote))

        rc, _, err = await self._run_git(repo_dir, "push", remote, branch)
        if rc != 0:
            logger.error("git push failed: %s", err)
            return await _fail(classify_push_failure(
                err, branch=branch, remote=remote,
            ))
        self._last_push_status[project_id] = {"ok": True, "reason": "ok"}
        return True

    async def clone(self, url: str, dest_path: str) -> bool:
        """git clone 远程仓库到指定路径"""
        cmd = ["git", "clone", url, dest_path]
        # 和 _run_git 同样的两条：给超时（clone 是网络操作，走长档）+ 换线程，
        # 否则一次卡死的 clone 会把整个事件循环钉住。
        def _blocking():
            return run_background(
                cmd, capture_output=True, text=True,
                encoding="utf-8", errors="replace", check=False,
                timeout=_GIT_TIMEOUT_NETWORK,
            )
        t0 = time.time()
        try:
            loop = asyncio.get_running_loop()
            result = await loop.run_in_executor(None, _blocking)
            ok = (result.returncode == 0)
            if ok:
                logger.info("git clone 成功: %s -> %s", url, dest_path)
            else:
                logger.error("git clone 失败: %s", (result.stderr or "").strip())
            await self._record_git_command(
                cmd, "", result.returncode, (result.stdout or "").strip(),
                (result.stderr or "").strip(), "success" if ok else "error",
                int((time.time() - t0) * 1000),
            )
            return ok
        except subprocess.TimeoutExpired:
            logger.error("git clone 超时（>%ss）: %s", _GIT_TIMEOUT_NETWORK, url)
            await self._record_git_command(
                cmd, "", 124, "", f"git clone 超时（>{_GIT_TIMEOUT_NETWORK}s）",
                "timeout", int((time.time() - t0) * 1000),
            )
            return False
        except Exception as e:
            logger.error("git clone 异常: %s", e)
            await self._record_git_command(
                cmd, "", 1, "", str(e), "error", int((time.time() - t0) * 1000),
            )
            return False

    async def pull(self, project_id: str, remote: str = "origin", branch: str = None) -> bool:
        """git pull 拉取远程更新"""
        repo_dir = str(self._repo_path(project_id))
        if branch:
            rc, out, err = await self._run_git(repo_dir, "pull", remote, branch)
        else:
            rc, out, err = await self._run_git(repo_dir, "pull", remote)
        if rc != 0:
            logger.warning("git pull 失败: %s", err)
            return False
        logger.info("git pull 成功: %s", out[:200] if out else "up to date")
        return True

    async def set_remote(self, project_id: str, url: str, remote: str = "origin") -> bool:
        """设置远程仓库地址"""
        repo_dir = str(self._repo_path(project_id))

        rc, out, _ = await self._run_git(repo_dir, "remote")
        if rc:
            return False
        operation = "set-url" if remote in out.splitlines() else "add"
        rc, _, _ = await self._run_git(repo_dir, "remote", operation, remote, url)
        return rc == 0

    async def list_remotes(self, project_id: str) -> List[Dict]:
        """返回仓库所有 remote 列表（去重 fetch/push 相同 url）"""
        repo_dir = str(self._repo_path(project_id))
        rc, out, _ = await self._run_git(repo_dir, "remote", "-v")
        if rc != 0 or not out:
            return []
        seen: Dict[str, str] = {}
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 2:
                name, url = parts[0], parts[1]
                seen[name] = url  # 同名 remote fetch/push url 相同时去重
        return [{"name": n, "url": u} for n, u in seen.items()]

    async def add_remote(self, project_id: str, name: str, url: str) -> bool:
        """添加新 remote"""
        repo_dir = str(self._repo_path(project_id))
        rc, out, _ = await self._run_git(repo_dir, "remote")
        if name in (out or "").splitlines():
            await self._run_git(repo_dir, "remote", "set-url", name, url)
        else:
            rc, _, err = await self._run_git(repo_dir, "remote", "add", name, url)
            if rc != 0:
                logger.error("git remote add '%s' failed: %s", name, err)
                return False
        return True

    async def remove_remote(self, project_id: str, name: str) -> bool:
        """删除 remote"""
        repo_dir = str(self._repo_path(project_id))
        rc, _, err = await self._run_git(repo_dir, "remote", "remove", name)
        if rc != 0:
            logger.error("git remote remove '%s' failed: %s", name, err)
            return False
        return True

    # ==================== 分支管理 ====================

    async def create_branch(self, project_id: str, branch_name: str) -> bool:
        """创建并切换到新分支"""
        repo_dir = str(self._repo_path(project_id))
        rc, _, err = await self._run_git(repo_dir, "checkout", "-b", branch_name)
        if rc != 0:
            logger.error("create branch '%s' failed: %s", branch_name, err)
            return False
        logger.info("分支已创建并切换: %s", branch_name)
        return True

    async def switch_branch(self, project_id: str, branch_name: str) -> bool:
        """切换到指定分支。

        只做 checkout，不执行任何删除/覆盖操作（不再 git clean / checkout .）。
        未跟踪文件冲突或本地有未提交修改时，checkout 会失败并返回 False，
        由上层决定如何处理（2026-10-27 TestOGEngine 事故：git clean 误删源码）。
        """
        repo_dir = str(self._repo_path(project_id))
        rc, _, err = await self._run_git(repo_dir, "checkout", branch_name)
        if rc != 0:
            logger.error("switch branch '%s' failed: %s", branch_name, err)
            return False
        return True

    async def get_current_branch(self, project_id: str) -> str:
        """获取当前分支名"""
        repo_dir = str(self._repo_path(project_id))
        rc, out, _ = await self._run_git(repo_dir, "rev-parse", "--abbrev-ref", "HEAD")
        return out if rc == 0 else "main"

    async def get_branch_at_path(self, path: str) -> str:
        """读任意路径的当前 HEAD 分支（供环境管理显示真实 checkout）。
        失败返回空串；detached HEAD 返回 "HEAD"。"""
        if not path or not _P(path).exists():
            return ""
        try:
            rc, out, _ = await self._run_git(path, "rev-parse", "--abbrev-ref", "HEAD")
            return out.strip() if rc == 0 else ""
        except Exception:
            return ""

    async def get_primary_branch(self, project_id: str) -> str:
        """检测仓库主分支名（main 或 master）

        优先级：
        1. 远程 HEAD 指向（origin/HEAD → origin/main 或 origin/master）
        2. 本地是否存在 main / master 分支
        3. 默认返回 main
        """
        branches = await self.list_branches(project_id)
        # 检查远程 HEAD 指向
        repo_dir = str(self._repo_path(project_id))
        rc, out, _ = await self._run_git(repo_dir, "symbolic-ref", "refs/remotes/origin/HEAD")
        if rc == 0 and out:
            # out 形如 refs/remotes/origin/main
            prefix = "refs/remotes/origin/"
            if out.startswith(prefix):
                return out[len(prefix):]
        # 本地分支检测
        if "main" in branches:
            return "main"
        if "master" in branches:
            return "master"
        return "main"

    async def push_branch(self, project_id: str, branch_name: str, remote: str = "origin") -> bool:
        """推送分支到远程"""
        repo_dir = str(self._repo_path(project_id))
        rc, _, err = await self._run_git(repo_dir, "push", "-u", remote, branch_name)
        if rc != 0:
            logger.error("push branch '%s' failed: %s", branch_name, err)
            return False
        return True

    async def merge_branch(self, project_id: str, source: str, target: str,
                           message: str = None, keep_conflict: bool = False, *, push: bool = False) -> Dict:
        """将 source 分支合并到 target 分支，返回结果

        keep_conflict=False（默认）：冲突时 abort，保持原状。
        keep_conflict=True：冲突时**不** abort，保留冲突标记和 index 中的冲突条目，
          额外返回 `conflict_files` 供调用方尝试自动解决；调用方如果失败请显式
          abort_merge()。
        """
        repo_dir = str(self._repo_path(project_id))

        # 切到目标分支
        rc, _, err = await self._run_git(repo_dir, "diff", "--cached", "--quiet", "--")
        if rc:
            return {"success": False, "error": err or "暂存区有未提交的修改，未切换分支或合并"}
        rc, _, err = await self._run_git(repo_dir, "checkout", target)
        if rc != 0:
            return {"success": False, "error": f"切换到 {target} 失败: {err}"}

        # 合并
        merge_msg = message or f"merge: {source} → {target}"
        rc, out, err = await self._run_git(repo_dir, "merge", source, "--no-ff", "-m", merge_msg)
        if rc != 0:
            if keep_conflict:
                # 保留冲突让调用方处理；把冲突文件列表也返回
                conflict_files = await self._list_conflict_files(repo_dir)
                return {
                    "success": False,
                    "error": f"合并冲突: {err}",
                    "conflict_files": conflict_files,
                    "repo_dir": repo_dir,
                    "has_conflict": True,
                }
            await self._run_git(repo_dir, "merge", "--abort")
            return {"success": False, "error": f"合并冲突: {err}"}

        # 获取合并后的 commit hash
        rc, hash_out, _ = await self._run_git(repo_dir, "rev-parse", "--short", "HEAD")
        commit_hash = hash_out if rc == 0 else None

        # push
        pushed = await self.push(project_id, allow_protected=True) if push else False

        logger.info("🔀 分支合并: %s → %s (commit: %s, pushed: %s)", source, target, commit_hash, pushed)
        return {"success": True, "commit": commit_hash, "pushed": pushed}

    async def _list_conflict_files(self, repo_dir: str) -> List[str]:
        """在 merge 冲突状态下列出冲突文件（unmerged paths）"""
        rc, out, _ = await self._run_git(repo_dir, "diff", "--name-only", "--diff-filter=U")
        if rc != 0 or not out:
            return []
        return [p.strip() for p in out.split("\n") if p.strip()]

    async def abort_merge(self, project_id: str) -> bool:
        """中止正在进行的 merge"""
        repo_dir = str(self._repo_path(project_id))
        rc, _, _ = await self._run_git(repo_dir, "merge", "--abort")
        return rc == 0

    async def finalize_merge(self, project_id: str, message: str = None, *, push: bool = False) -> Dict:
        """在冲突已解决（工作树无冲突标记、所有冲突文件已 git add）后，
        commit + push 完成 merge。

        message=None → 用 git 现有的 MERGE_MSG（merge 命令已写好的默认消息）。
        """
        repo_dir = str(self._repo_path(project_id))

        if message:
            rc, out, err = await self._run_git(repo_dir, "commit", "-m", message)
        else:
            rc, out, err = await self._run_git(repo_dir, "commit", "--no-edit")
        if rc != 0:
            return {"success": False, "error": f"commit 失败: {err or out}"}

        rc, hash_out, _ = await self._run_git(repo_dir, "rev-parse", "--short", "HEAD")
        commit_hash = hash_out if rc == 0 else None

        pushed = await self.push(project_id, allow_protected=True) if push else False
        logger.info("🔀 自动解冲突后提交: commit=%s, pushed=%s", commit_hash, pushed)
        return {"success": True, "commit": commit_hash, "pushed": pushed}

    async def list_branches(self, project_id: str) -> List[str]:
        """列出所有本地分支"""
        repo_dir = str(self._repo_path(project_id))
        rc, out, _ = await self._run_git(repo_dir, "branch", "--list")
        if rc != 0 or not out:
            return []
        return [b.strip().lstrip("* ") for b in out.split("\n") if b.strip()]

    async def list_branches_enriched(self, project_id: str) -> List[Dict[str, Any]]:
        """v0.19.1 仓库分支视图：含 upstream / ahead-behind / 最后一次提交 / 推测 parent

        输出按 committerdate 降序；parent 依靠 merge-base 启发算法，对 main/master/develop
        做候选，和自身 merge-base 最晚的那个视为直接父。找不到则 parent=None（作为根）。
        """
        repo_dir = str(self._repo_path(project_id))
        # 拉全量分支元数据（只取本地 refs）
        fmt = "%(refname:short)|%(upstream:short)|%(committerdate:iso-strict)|%(objectname:short)|%(subject)"
        rc, out, _ = await self._run_git(
            repo_dir, "for-each-ref", f"--format={fmt}", "refs/heads",
        )
        if rc != 0 or not out:
            return []

        current = (await self.get_current_branch(project_id)) or ""
        branches: List[Dict[str, Any]] = []
        names: List[str] = []
        for raw in out.splitlines():
            if not raw.strip():
                continue
            parts = raw.split("|", 4)
            if len(parts) < 5:
                parts += [""] * (5 - len(parts))
            name, upstream, cdate, sha, subject = parts
            branches.append({
                "name": name.strip(),
                "upstream": upstream.strip() or None,
                "last_commit_at": cdate.strip() or None,
                "last_commit_sha": sha.strip() or None,
                "last_commit_subject": subject.strip() or "",
                "ahead": 0,
                "behind": 0,
                "parent": None,
                "current": name.strip() == current,
            })
            names.append(name.strip())

        # ahead / behind —— upstream 有的话用 upstream，没有用启发 parent（后面再算）
        for b in branches:
            if b["upstream"]:
                ahead, behind = await self._ahead_behind(repo_dir, b["name"], b["upstream"])
                b["ahead"], b["behind"] = ahead, behind

        # 基于命名约定的 parent 推断（graph 分析对 merge-heavy 仓库会反直觉，
        # 因为 `merge: develop → main` 后 develop 就成了 main 的祖先）：
        #   - main / master           → 根（parent=None）
        #   - develop                 → main / master（若存在）
        #   - feat/* fix/* hotfix/*   → develop（若存在）否则 main / master
        #   - 其他                    → 按 merge-base 找最近的主干分支
        trunk = "main" if "main" in names else ("master" if "master" in names else None)
        has_develop = "develop" in names

        async def _pick_parent(child: str) -> Optional[str]:
            if child in ("main", "master"):
                return None
            if child == "develop":
                return trunk
            # feat/fix/hotfix 等特性分支
            if has_develop:
                # 只有当 develop 确实是 child 的祖先时才挂到 develop 下，
                # 否则挂到 trunk（避免 "feat/old 从 master 切出、develop 后来才建" 这种历史 edge case）
                anc_rc, _, _ = await self._run_git(
                    repo_dir, "merge-base", "--is-ancestor", "develop", child,
                )
                if anc_rc == 0:
                    return "develop"
            return trunk

        for b in branches:
            # 候选分支本身：parent 也允许其他 candidate（形成 main→develop→master 链）
            parent = await _pick_parent(b["name"])
            b["parent"] = parent

            # 对没 upstream 的分支，用 parent 当基准算 ahead/behind
            if b["ahead"] == 0 and b["behind"] == 0 and not b["upstream"] and parent:
                ahead, behind = await self._ahead_behind(repo_dir, b["name"], parent)
                b["ahead"], b["behind"] = ahead, behind

        # 按 committerdate 降序
        branches.sort(key=lambda x: x.get("last_commit_at") or "", reverse=True)
        return branches

    async def _ahead_behind(self, repo_dir: str, a: str, b: str) -> tuple:
        """返回 (a 相对 b 领先数, a 相对 b 落后数)"""
        rc, out, _ = await self._run_git(
            repo_dir, "rev-list", "--left-right", "--count", f"{a}...{b}",
        )
        if rc != 0 or not out:
            return 0, 0
        try:
            left, right = out.strip().split()
            return int(left), int(right)
        except Exception:
            return 0, 0

    async def ensure_branch(self, project_id: str, branch_name: str, from_branch: str = None):
        """确保分支存在，不存在则创建（从 from_branch 或当前分支）"""
        branches = await self.list_branches(project_id)
        if branch_name not in branches:
            repo_dir = str(self._repo_path(project_id))
            if from_branch and from_branch in branches:
                # 从指定分支创建
                await self._run_git(repo_dir, "branch", branch_name, from_branch)
            else:
                await self._run_git(repo_dir, "branch", branch_name)
            logger.info("🌿 分支 %s 已创建", branch_name)

    # ==================== 高级操作 ====================

    def delivery_path(self, project_id, raw):
        root = self._repo_path(project_id).resolve()
        path = Path(raw)
        if (not path.parts or path.is_absolute() or path.drive or ".." in path.parts
                or any(part.lower() == ".git" for part in path.parts)):
            raise ValueError(f"不是项目产物文件：{raw}")
        dest = root / path
        if dest.resolve() != dest or not dest.resolve().is_relative_to(root) or dest.is_dir():
            raise ValueError(f"产物路径不是工作区内的普通文件：{raw}")
        return path.as_posix()

    async def deliver(self, project_id, files, message, *, policy, author, media=None, sanitize=False):
        """同一批产物（文字及二进制）一起检查、写入及提交。无关的 index 内容保持原样。"""
        root = self._repo_path(project_id)
        media = media or {}
        paths = [self.delivery_path(project_id, p) for p in (*files, *media)]
        if len({os.path.normcase(p) for p in paths}) != len(paths):
            raise ValueError("重复的产物路径")
        lock = self._delivery_locks.setdefault(str(root.resolve()).casefold(), asyncio.Lock())
        async with lock:
            if policy.commits and paths:
                if not (root / ".git").exists():
                    raise RuntimeError("工作区不是 Git 仓库；请先初始化，或选择「自行管理」")
                # 不覆盖暂存、未暂存或未跟踪的同路径文件。
                dirty = await self._delivery_status(project_id, paths)
                if dirty:
                    raise DeliveryConflict("目标文件已有改动，请先审阅：" + "、".join(p for _, p in dirty))
            if sanitize:
                await self.write_files(project_id, files)
            else:
                for p, content in files.items():
                    await self.write_file(project_id, p, content)
            for p, content in media.items():
                dest = root / p
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(content)
            sha = await self.commit(project_id, message, author, paths=paths) if policy.commits else None
            attempted = bool(sha and policy.push)
            pushed = await self.push(project_id, protect_primary=True) if attempted else False
            return {"files_count": len(paths), "files": paths, "commit_hash": sha, "pushed": pushed,
                    "push_attempted": attempted, "manual_mode": not policy.commits}

    async def write_and_commit(
        self,
        project_id: str,
        files: Dict[str, str],
        message: str,
        agent: str = "AI Agent",
    ) -> Optional[Dict]:
        """
        批量写入文件 + commit + push
        返回: {"commit_hash": "abc1234", "files_count": 3, "files": [...]}
        """
        if not files:
            return None

        from database import db
        from git_policy import project_policy
        return await self.deliver(project_id, files, message, policy=await project_policy(db, project_id),
                                  author=agent, sanitize=True)

    async def write_files_only(
        self,
        project_id: str,
        files: Dict[str, str],
    ) -> Optional[Dict]:
        """
        手动挡：只写入文件，不 commit、不 push。
        文件写入 git_repo_path 对应目录（工作区直接修改）。
        返回: {"files_count": N, "files": [...]}
        """
        if not files:
            return None
        written = await self.write_files(project_id, files)
        return {
            "commit_hash": None,
            "files_count": len(written),
            "files": list(files.keys()),
            "pushed": False,
            "manual_mode": True,
        }

    # ==================== 查询 ====================

    async def get_commit_detail(self, project_id: str, sha: str) -> Optional[Dict]:
        return await git_history.commit(self._run_git, str(self._repo_path(project_id)), sha)

    async def get_log(self, project_id: str, limit: int = 20) -> List[Dict]:
        return await git_history.log(self._run_git, str(self._repo_path(project_id)), limit)

    async def get_file_tree(self, project_id: str, max_depth: int = 3,
                            max_entries: int = 500) -> Dict:
        """获取仓库文件树（深度和每层条数都有上限）

        为什么要有上限：这里是一次性递归 + 一次性序列化成 JSON。项目 OG 的
        I:\\A_Works\\OG2\\P4\\UE5 递归下去有 103 万个文件，不设限的话这个调用
        直接把页面挂死（仓库页和 workbench 的文件树都吃这个接口）。

        超限的目录返回 children: [] + truncated: true，前端据此提示。
        需要看深层内容请走 /api/projects/{pid}/repos/{key}/tree 的懒加载接口。
        """
        repo_dir = self._repo_path(project_id)
        if not repo_dir.exists():
            return {"name": project_id, "children": []}

        _SKIP_DIRS = {
            "__pycache__", "node_modules", "dist", "target", "Binaries",
            "Intermediate", "Saved", "DerivedDataCache", ".venv", "venv",
        }
        _SKIP_MEDIA = {".mp4", ".mov", ".mkv", ".webm", ".wav"}

        def _skip_item(item: Path, relative: str) -> bool:
            if item.name in _SKIP_DIRS:
                return True
            rel_parts = relative.replace("\\", "/").split("/") if relative else []
            parts = rel_parts + [item.name]
            if "works" in parts:
                if item.is_dir() and item.name in {"video", "archive"}:
                    return True
                if item.is_file() and item.suffix.lower() in _SKIP_MEDIA:
                    return True
            return False

        def _scan_dir(path: Path, relative: str = "", depth: int = 0) -> List[Dict]:
            children = []
            try:
                items = sorted(path.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
            except PermissionError:
                return children

            truncated = len(items) > max_entries
            if truncated:
                items = items[:max_entries]

            for item in items:
                if item.name.startswith("."):
                    continue
                if _skip_item(item, relative):
                    continue

                rel_path = f"{relative}/{item.name}" if relative else item.name

                if item.is_dir():
                    if depth + 1 >= max_depth:
                        # 到深度上限：不再往下扫，但保留节点本身
                        children.append({
                            "name": item.name,
                            "path": rel_path,
                            "type": "directory",
                            "children": [],
                            "truncated": True,
                        })
                        continue
                    sub_children = _scan_dir(item, rel_path, depth + 1)
                    children.append({
                        "name": item.name,
                        "path": rel_path,
                        "type": "directory",
                        "children": sub_children,
                    })
                else:
                    children.append({
                        "name": item.name,
                        "path": rel_path,
                        "type": "file",
                        "size": item.stat().st_size,
                    })

            if truncated:
                children.append({
                    "name": f"⋯ 条目过多，仅显示前 {max_entries} 项",
                    "path": relative,
                    "type": "truncated",
                })
            return children

        return {
            "name": project_id,
            "path": "",
            "type": "directory",
            "children": _scan_dir(repo_dir),
            "max_depth": max_depth,
        }

    def _normalize_rel_path(self, file_path: str) -> str:
        """规范化仓库相对路径：统一分隔符、去掉前导 /、去掉 ./"""
        path = (file_path or "").replace("\\", "/").strip()
        path = path.lstrip("/")
        while path.startswith("./"):
            path = path[2:]
        return path

    def _disk_file_exists(self, repo_dir: Path, rel_path: str) -> bool:
        """安全检查磁盘文件是否在仓库内且存在（避免 Path / '/abs' 逃逸）"""
        if not rel_path or ".." in rel_path.split("/"):
            return False
        target = repo_dir.joinpath(*rel_path.split("/"))
        try:
            target.resolve().relative_to(repo_dir.resolve())
        except ValueError:
            return False
        return target.is_file()

    @staticmethod
    def _find_worktree_files(repo_dir: Path, name: str) -> list[str]:
        matches = []
        needle = name.casefold()
        ignored_dirs = {".git", "intermediate", "binaries"}
        for directory, dirs, files in os.walk(repo_dir):
            dirs[:] = [d for d in dirs if d.casefold() not in ignored_dirs]
            for file in files:
                if file.casefold() != needle:
                    continue
                candidate = Path(directory) / file
                if candidate.is_file():
                    matches.append(candidate.relative_to(repo_dir).as_posix())
        return matches

    async def resolve_file_path(self, project_id: str, file_path: str,
                                branch: str = None) -> Optional[str]:
        """将聊天/日志中的路径解析为仓库内真实相对路径。

        支持：裸文件名（DefaultEngine.ini → Config/DefaultEngine.ini）、
        前导斜杠、大小写近似、git ls-files / 磁盘搜索。
        """
        repo_dir = self._repo_path(project_id)
        path = self._normalize_rel_path(file_path)
        if not path:
            return None

        async def _exists(rel: str) -> bool:
            if self._disk_file_exists(repo_dir, rel):
                return True
            ref = f"{branch}:{rel}" if branch else f"HEAD:{rel}"
            rc, _, _ = await self._run_git(str(repo_dir), "cat-file", "-e", ref)
            return rc == 0

        if await _exists(path):
            return path

        name = Path(path).name
        # 裸文件名 / 仅一层：尝试常见工程前缀（UE Config 等）
        if "/" not in path or not await _exists(path):
            prefixes = (
                "Config/", "Source/", "Content/", "Plugins/",
                "backend/", "frontend/", "src/", "app/", "lib/",
            )
            # 扩展名启发
            lower = name.lower()
            if lower.endswith(".ini"):
                prefixes = ("Config/",) + prefixes
            elif lower.endswith((".cpp", ".h", ".hpp", ".c", ".cs")):
                prefixes = ("Source/",) + tuple(p for p in prefixes if p != "Source/")

            candidates = []
            if "/" not in path:
                candidates.extend(f"{p}{name}" for p in prefixes)
                candidates.append(name)
            else:
                # 已有目录但找不到：再试 basename + 前缀
                candidates.extend(f"{p}{name}" for p in prefixes)

            seen = set()
            for cand in candidates:
                if cand in seen:
                    continue
                seen.add(cand)
                if await _exists(cand):
                    return cand

        # git ls-files 按 basename 搜
        rc, out, _ = await self._run_git(str(repo_dir), "ls-files", f"**/{name}", name)
        matches = []
        if rc == 0 and out:
            for line in out.splitlines():
                m = line.strip().replace("\\", "/")
                if m and Path(m).name.lower() == name.lower():
                    matches.append(m)

        # 未跟踪文件的磁盘搜索不占用事件循环，避免在大型工作区里拖住其他请求。
        if not matches:
            matches = await asyncio.to_thread(self._find_worktree_files, repo_dir, name)

        if not matches:
            return None

        def _rank(m: str) -> tuple:
            ml = m.lower()
            nl = name.lower()
            # 精确大小写优先；Config/*.ini、Source/* 优先；路径越短越好
            return (
                0 if Path(m).name == name else 1,
                0 if ml.startswith("config/") and nl.endswith(".ini") else 1,
                0 if ml.startswith("source/") else 1,
                m.count("/"),
                len(m),
            )

        matches.sort(key=_rank)
        return matches[0]

    async def get_file_content(self, project_id: str, file_path: str,
                               branch: str = None) -> Optional[str]:
        """读取仓库中的文件内容。
        branch 不为空时用 git show branch:path，不依赖工作目录当前分支。
        """
        repo_dir = self._repo_path(project_id)
        file_path = self._normalize_rel_path(file_path)
        if not file_path:
            return None

        # 优先用 git show 读取指定分支（不受工作目录当前分支影响）
        if branch:
            rc, out, _ = await self._run_git(
                str(repo_dir), "show", f"{branch}:{file_path}"
            )
            if rc == 0:
                return out
            # 分支读取失败，降级到工作目录
        else:
            # 没有指定分支时，先尝试 git show HEAD:path（读已提交内容）
            rc, out, _ = await self._run_git(
                str(repo_dir), "show", f"HEAD:{file_path}"
            )
            if rc == 0:
                return out

        # 最终降级：直接读工作目录文件（兼容未提交的文件）
        if not self._disk_file_exists(repo_dir, file_path):
            return None
        target = repo_dir.joinpath(*file_path.split("/"))
        try:
            return target.read_text(encoding="utf-8")
        except Exception:
            return None

    async def get_diff(self, project_id: str, commit_hash: str = None) -> str:
        """获取 diff"""
        repo_dir = str(self._repo_path(project_id))

        if commit_hash:
            rc, out, _ = await self._run_git(repo_dir, "show", "--stat", commit_hash)
        else:
            rc, out, _ = await self._run_git(repo_dir, "diff", "--stat")

        return out if rc == 0 else ""

    def repo_exists(self, project_id: str) -> bool:
        """检查项目仓库是否存在"""
        repo_dir = self._repo_path(project_id)
        return (repo_dir / ".git").exists()

    async def path_exists_in_ref(self, project_id: str, file_path: str, ref: str) -> bool:
        """指定 ref 里是否存在该相对路径文件。"""
        if not file_path or not ref:
            return False
        rel = self._normalize_rel_path(file_path)
        repo_dir = str(self._repo_path(project_id))
        rc, _, _ = await self._run_git(repo_dir, "cat-file", "-e", f"{ref}:{rel}")
        return rc == 0

    async def revert_paths(
        self,
        project_id: str,
        paths: List[str],
        *,
        base_ref: Optional[str] = None,
        commit: bool = True,
        message: str = "revert: cancel ticket",
        author: str = "Operator",
    ) -> Dict[str, Any]:
        """按路径恢复工作树到 base_ref（默认主分支），不在暂存区登记回滚。

        不做整分支 reset，避免误伤同需求下其它工单的改动。
        返回 {restored, deleted, skipped, commit_hash, base_ref, errors}。
        """
        result: Dict[str, Any] = {
            "restored": [], "deleted": [], "skipped": [],
            "commit_hash": None, "base_ref": base_ref, "errors": [],
        }
        if not paths:
            return result
        if not self.repo_exists(project_id):
            result["errors"].append("仓库不存在")
            return result

        repo_path = self._repo_path(project_id)
        repo_dir = str(repo_path)

        if not base_ref:
            try:
                base_ref = await self.get_primary_branch(project_id)
            except Exception:
                base_ref = "HEAD"
            # 确认 ref 可用；主分支名可能是 origin/main 本地无跟踪
            rc, _, _ = await self._run_git(repo_dir, "rev-parse", "--verify", base_ref)
            if rc != 0:
                for cand in ("main", "master", "develop", "HEAD"):
                    rc2, _, _ = await self._run_git(repo_dir, "rev-parse", "--verify", cand)
                    if rc2 == 0:
                        base_ref = cand
                        break
        result["base_ref"] = base_ref

        seen = set()
        for raw in paths:
            rel = safe_revert_path(raw)
            if not rel:
                result["skipped"].append(raw)
                continue
            if rel in seen:
                continue
            seen.add(rel)
            try:
                target = _revert_target(repo_path, rel)
                if target is None:
                    result["skipped"].append(rel)
                    continue
                existed = await self.path_exists_in_ref(project_id, rel, base_ref)
                if existed:
                    rc, _, err = await self._run_git(
                        repo_dir, "restore", "--worktree", f"--source={base_ref}", "--", ":(literal)" + rel,
                        allow_destructive=True,
                    )
                    if rc != 0:
                        result["errors"].append(f"{rel}: 恢复失败 {err[:120]}")
                        continue
                    result["restored"].append(rel)
                else:
                    if target.exists():
                        if target.is_dir():
                            shutil.rmtree(target)
                        else:
                            target.unlink()
                        result["deleted"].append(rel)
                    else:
                        result["skipped"].append(rel)
            except Exception as e:
                result["errors"].append(f"{rel}: {e}")

        if commit and (result["restored"] or result["deleted"]):
            hash_ = await self.commit(project_id, message, author=author,
                                      paths=[*result["restored"], *result["deleted"]])
            result["commit_hash"] = hash_
        return result

    async def remove_tree(self, project_id: str, rel_dir: str) -> bool:
        """删除仓库内相对目录（如 openspec/changes/c-xxx），不自动 commit。"""
        rel = safe_revert_path(rel_dir)
        if not rel:
            return False
        target = _revert_target(self._repo_path(project_id), rel)
        if target is None or not target.exists():
            return False
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
        return True


# 全局实例
git_manager = GitManager()
