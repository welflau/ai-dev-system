"""全局聊天的本地文件预览入口。"""
from fastapi import HTTPException
from api import local_preview as local_files
from repositories import projects as project_repo
from services.chat.preview_roots import project_roots
from .payloads import LocalPreviewRequest


def register(router, get_store):
    @router.post("/local-preview")
    async def global_local_preview(req: LocalPreviewRequest):
        """全局助手气泡里的文件：对上磁盘路径后返回正文或图片标记。"""
        db = get_store()
        found = local_files.resolve_local_file(req.path, req.hints)
        if found is None:
            try:
                rows = await project_repo.all_workspace_paths(db)
                proj_roots = project_roots(rows)
                if proj_roots:
                    found = local_files.resolve_local_file(req.path, [*req.hints, *proj_roots])
            except Exception:
                pass
        if found is None:
            raise HTTPException(404, f"找不到文件: {req.path}")
        try:
            return local_files.read_local_preview(found)
        except PermissionError as e:
            raise HTTPException(403, str(e))
        except FileNotFoundError:
            raise HTTPException(404, f"找不到文件: {req.path}")
        except OSError as e:
            raise HTTPException(400, f"读取失败: {e}")

    return global_local_preview
