"""HTTP 与聊天共用的无损工作区创建逻辑。"""
from dataclasses import dataclass
from git_policy import new_policy


@dataclass(frozen=True)
class _RepositorySetup:
    status: str
    message: str
    pushed: bool = False


def _has_content(path):
    return path.is_dir() and next(path.iterdir(), None) is not None


async def _prepare_repository(manager, project_id, path, name, description, remote, explicit_path, *, policy=None):
    policy = policy or new_policy(path, remote)
    repo = str(path)
    manager.set_project_path(project_id, repo)
    # 非空目录是导入；普通工作区、Git worktree（.git 文件）、已有仓库都不能重建索引。
    if _has_content(path):
        if explicit_path and remote and (path / ".git").exists():
            if not await manager.set_remote(project_id, remote):
                raise RuntimeError("设置已有仓库远程地址失败")
        return _RepositorySetup("imported", "（已关联本地目录）")
    if remote:
        if await manager.clone(remote, repo):
            return _RepositorySetup("cloned", "（已克隆远程仓库）")
        raise RuntimeError("克隆未完成；保留现有文件，没有初始化替代仓库")
    path.mkdir(parents=True, exist_ok=True)
    if not policy.commits:
        return _RepositorySetup("workspace", "（工作区由用户管理）")
    for directory in manager.REPO_DIRS:
        (path / directory).mkdir(parents=True, exist_ok=True)
    with (path / "README.md").open("x", encoding="utf8") as stream:
        stream.write(f"# {name}\n\n{description or '由 AI 自动开发系统创建的项目'}\n")
    with (path / ".gitignore").open("x", encoding="utf8") as stream:
        stream.write("__pycache__/\n*.py[cod]\n.venv/\nvenv/\n.idea/\n.vscode/\n.DS_Store\nThumbs.db\n.env\n*.log\n")

    async def checked(*args):
        rc, _, error = await manager._run_git(repo, *args)
        if rc:
            raise RuntimeError(f"Git {args[0]} 失败：{error or rc}")

    await checked("init", "-b", "main")
    await checked("add", "--", "README.md", ".gitignore")
    await checked("commit", "-m", f"init: {name} - project initialized by AI Dev System",
                  "--author", "AI Dev System <ai@dev-system.local>")
    return _RepositorySetup("initialized", "（已初始化本地仓库）")
