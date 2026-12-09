"""项目环境的部署、停止和预览资源。"""
import git_manager as git_runtime
from environment_state import project_environments
from runtime_facade import agents_deploy
from pathlib import Path
from fastapi import HTTPException
from repositories import projects as project_repo
from git_manager import git_manager


def register_services(router, *, ensure_git_path, get_store):
    @router.get("/{project_id}/environments")
    async def get_project_environments(project_id: str):
        """获取项目三个环境的状态"""
        rows = await project_environments(get_store(), project_id, agents_deploy().DeployAgent._preview_servers)
        if rows is None:
            raise HTTPException(404, "项目不存在")
        return {"environments": rows}

    @router.post("/{project_id}/environments/{env_type}/deploy")
    async def deploy_environment(project_id: str, env_type: str):
        """手动触发环境部署"""
        DeployAgent = agents_deploy().DeployAgent

        if env_type not in ("dev", "test", "prod"):
            raise HTTPException(400, "环境类型无效，可选: dev, test, prod")

        project = await project_repo.get_identity(get_store(), project_id)
        if not project:
            raise HTTPException(404, "项目不存在")

        ensure_git_path(project)

        # 引擎项目不适合 HTTP 静态预览 —— 返回明确原因，不要报 500「部署失败」
        skip_reason = await DeployAgent._skip_preview_reason(
            project_id, env_type, str(git_runtime.git_manager._repo_path(project_id)),
        )
        if skip_reason:
            return {"status": "skipped", "env_type": env_type, "reason": skip_reason}

        url = await DeployAgent.deploy_env(project_id, env_type)
        if url:
            return {"status": "ok", "url": url, "env_type": env_type}
        raise HTTPException(500, f"{env_type} 环境部署失败")

    @router.post("/{project_id}/environments/{env_type}/stop")
    async def stop_environment(project_id: str, env_type: str):
        """停止环境"""
        DeployAgent = agents_deploy().DeployAgent

        if env_type not in ("dev", "test", "prod"):
            raise HTTPException(400, "环境类型无效")

        await DeployAgent.stop_env(project_id, env_type)
        return {"status": "ok", "env_type": env_type}

    return get_project_environments, deploy_environment, stop_environment


def register_preview(router, *, get_git, ensure_git_path, get_store):
    @router.get("/{project_id}/preview/{env_type}")
    async def redirect_project_preview_root(project_id: str, env_type: str):
        """重定向到内置静态预览入口 index.html"""
        from fastapi.responses import RedirectResponse
        return RedirectResponse(url=f"/api/projects/{project_id}/preview/{env_type}/index.html")

    @router.get("/{project_id}/preview/{env_type}/{asset_path:path}")
    async def serve_project_preview_asset(project_id: str, env_type: str, asset_path: str = "index.html"):
        """使用 ADS 8000 端口直接托管 Web/H5 项目的 dev/test/prod 静态预览产物（dist/ 或根目录）。

        不再拉起额外的 `python -m http.server <9xxx>` 子进程，彻底避免 Cursor IDE
        自动监听新端口并弹出多个内置 Simple Browser 标签页。
        """
        from fastapi.responses import FileResponse as FR
        if env_type not in ("dev", "test", "prod"):
            raise HTTPException(400, "环境类型无效")

        project = await project_repo.get_project(get_store(), project_id)
        if not project:
            raise HTTPException(404, "项目不存在")
        ensure_git_path(project)

        repo_path = str(get_git()._repo_path(project_id))
        deploy_dir = Path(repo_path) if env_type == "dev" else Path(f"{repo_path}_{env_type}")
        if not deploy_dir.is_dir():
            deploy_dir = Path(repo_path)

        serve_root = (deploy_dir / "dist") if (deploy_dir / "dist" / "index.html").is_file() else deploy_dir
        rel = (asset_path or "index.html").strip().lstrip("/").replace("\\", "/")
        if not rel or ".." in rel.split("/"):
            rel = "index.html"

        target = (serve_root / rel).resolve()
        try:
            target.relative_to(serve_root.resolve())
        except ValueError:
            raise HTTPException(403, "非法路径")

        if target.is_dir():
            target = target / "index.html"
        if not target.is_file():
            raise HTTPException(404, f"预览资源不存在: {rel}")

        return FR(str(target))

    return redirect_project_preview_root, serve_project_preview_asset
