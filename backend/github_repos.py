"""GitHub 仓库创建与存在性检查；项目 API 和聊天动作共用。"""
import asyncio
import logging
import re

DEFAULT_ORG = "AiDS-Projects"
logger = logging.getLogger(__name__)


async def create_repository(context: dict) -> dict:
    repo_name   = (context.get("repo_name") or "").strip()
    description = (context.get("description") or "").strip()
    private     = context.get("private", True)
    org         = (context.get("org") or DEFAULT_ORG).strip()

    if not repo_name:
        return dict(success=False, error="repo_name 不能为空")

    # 简单清理：只允许字母数字和连字符
    repo_name = re.sub(r"[^a-zA-Z0-9._-]", "-", repo_name).strip("-")
    if not repo_name:
        return dict(success=False, error="仓库名称包含非法字符，请使用字母/数字/连字符")

    full_name  = f"{org}/{repo_name}"
    visibility = "--private" if private else "--public"

    cmd = ["gh", "repo", "create", full_name, visibility]
    if description:
        cmd += ["--description", description]

    logger.info("创建 GitHub 仓库: %s", full_name)

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
        out = stdout.decode("utf-8", errors="replace").strip()
        err = stderr.decode("utf-8", errors="replace").strip()

        if proc.returncode != 0:
            logger.warning("gh repo create 失败: %s", err)
            return dict(
                success=False,
                error=f"创建仓库失败：{err or '未知错误'}",
            )

        # gh 输出形如 https://github.com/AiDS-Projects/jump-game
        url = out.split("\n")[0].strip()
        if not url.startswith("https://"):
            url = f"https://github.com/{full_name}"

        # 补 .git 后缀（git clone 标准格式）
        git_url = url if url.endswith(".git") else url + ".git"

        logger.info("GitHub 仓库已创建: %s", git_url)
        return dict(
            success=True,
            message=f"GitHub 仓库已创建：{git_url}",
            data={
                "type":           "github_repo_created",
                "repo_name":      repo_name,
                "org":            org,
                "full_name":      full_name,
                "html_url":       url,
                "git_remote_url": git_url,
                "private":        private,
            },
        )

    except asyncio.TimeoutError:
        return dict(success=False, error="gh CLI 超时（30s），请检查网络或 gh 是否已登录")
    except FileNotFoundError:
        return dict(
            success=False,
            error="未找到 gh CLI，请先安装：winget install GitHub.cli，然后 gh auth login",
        )
    except Exception as e:
        return dict(success=False, error=f"执行异常：{e}")


async def ensure_existing_remote(git_remote_url: str, project_name: str) -> None:
    """
    检查 GitHub 仓库是否存在，不存在则用 gh CLI 自动创建。
    避免项目创建后 git push 报 'Repository not found'。
    """
    # 从 URL 提取 owner/repo，如 https://github.com/AiDS-Projects/ThunderStrike.git
    m = re.search(r"github\.com[:/](.+?)(?:\.git)?$", git_remote_url)
    if not m:
        return
    full_name = m.group(1).strip("/")
    try:
        # gh repo view 能访问到说明仓库存在
        proc = await asyncio.create_subprocess_exec(
            "gh", "repo", "view", full_name,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.communicate(), timeout=10)
        if proc.returncode == 0:
            return  # 仓库存在，无需创建
    except Exception:
        pass

    # 仓库不存在，自动创建
    logger.info("GitHub 仓库 %s 不存在，自动创建...", full_name)
    try:
        proc = await asyncio.create_subprocess_exec(
            "gh", "repo", "create", full_name, "--private",
            "--description", f"{project_name} - created by ADS",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
        if proc.returncode == 0:
            logger.info("GitHub 仓库已自动创建: %s", full_name)
        else:
            logger.warning("自动创建 GitHub 仓库失败 (%s): %s", full_name,
                           stderr.decode("utf-8", errors="replace").strip())
    except Exception as e:
        logger.warning("_ensure_github_repo_exists 异常: %s", e)
