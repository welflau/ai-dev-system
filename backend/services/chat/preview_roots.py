"""提取已登记的项目路径，仅用于定位聊天预览候选文件。"""
import json


def project_roots(rows):
    proj_roots: list[str] = []
    for r in rows or []:
        gp = (r.get("git_repo_path") or "").strip()
        if gp:
            proj_roots.append(gp)
        ep = r.get("extra_paths")
        if ep:
            try:
                items = json.loads(ep) if isinstance(ep, str) else ep
                for it in items or []:
                    p = (it.get("path") if isinstance(it, dict) else str(it or "")).strip()
                    if p:
                        proj_roots.append(p)
            except (TypeError, ValueError, AttributeError):
                pass
    return proj_roots
