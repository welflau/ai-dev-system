"""项目与用户级配置包的清单、安装和移除。"""
from services import project_pack_catalog
import events
import asyncio
from runtime_facade import skill_catalog
import json
from pathlib import Path
from fastapi import HTTPException, Request
from repositories import projects as project_repo
from repositories import pack_records


def register_detail(router, *, pack_manager):
    @router.get("/packs/{pack_name}/detail")
    async def get_pack_detail(pack_name: str):
        """返回指定 Pack 的内容清单：agents / commands / skills / mcps / hooks / rules。"""
        pack_dir = pack_manager().root / pack_name
        if not pack_dir.exists():
            raise HTTPException(404, f"Pack '{pack_name}' 不存在")

        meta_file = pack_dir / "pack.json"
        if not meta_file.exists():
            raise HTTPException(404, f"Pack '{pack_name}' 缺少 pack.json")

        return await asyncio.to_thread(project_pack_catalog.describe, pack_dir, pack_name)

    return get_pack_detail


def register_user(router, *, pack_manager, require_user_access, validate_pack_name, get_store):
    @router.get("/packs/user")
    async def get_user_packs(request: Request):
        """获取已安装到用户主目录的 ConfigPack 列表。"""
        require_user_access(request)
        rows = await pack_records.user_records(get_store())
        all_packs = {p["name"]: p for p in pack_manager().list()}
        result = []
        for row in rows:
            meta = all_packs.get(row["pack_name"], {})
            result.append({
                "id": row["id"],
                "pack_name": row["pack_name"],
                "display_name": meta.get("display_name", row["pack_name"]),
                "description": meta.get("description", ""),
                "tags": meta.get("tags", []),
                "contains": meta.get("contains", []),
                "targets": json.loads(row.get("targets") or "[]"),
                "install_root": row.get("install_root") or "",
                "installed_at": row["installed_at"],
            })
        return {"packs": result, "home": str(Path.home())}

    @router.get("/packs/user/available")
    async def get_user_available_packs(request: Request):
        """获取可安装到用户目录的 Pack 列表（排除已安装的）。"""
        require_user_access(request)
        installed_names = await pack_records.user_names(get_store())
        available = [p for p in pack_manager().list() if p["name"] not in installed_names]
        return {"packs": available}

    @router.post("/packs/user/{pack_name}/install")
    async def install_pack_for_user(pack_name: str, request: Request):
        """把 Pack 安装到用户主目录 ~/.{cli}/，一次安装覆盖本机所有项目与 4 个 CLI。"""
        require_user_access(request)
        validate_pack_name(pack_name)
        result = await asyncio.to_thread(pack_manager().install, pack_name, project_path="", project_ctx={}, scope="user")
        if not result["success"]:
            err_msg = "; ".join(result.get("errors", ["安装失败"]))
            raise HTTPException(400, err_msg)

        await pack_records.record_user_install(get_store(), pack_name, result.get("installed_targets", []), result.get("install_root", ""))

        return {
            "success": True,
            "pack_name": pack_name,
            "scope": "user",
            "install_root": result.get("install_root", ""),
            "installed_targets": result.get("installed_targets", []),
            "copied_files": result.get("copied_files", []),
            "skipped": result.get("skipped", []),
            "errors": result.get("errors", []),
        }

    @router.delete("/packs/user/{pack_name}")
    async def uninstall_user_pack_record(pack_name: str, request: Request):
        """移除用户级安装记录（不删除 ~/.{cli}/ 下已 copy 的文件，文件归用户所有）。"""
        require_user_access(request)
        validate_pack_name(pack_name)
        await pack_records.remove_user_record(get_store(), pack_name)
        return {"success": True, "note": "记录已移除，用户目录下的文件不受影响"}

    return (
        get_user_packs,
        get_user_available_packs,
        install_pack_for_user,
        uninstall_user_pack_record,
    )


def register_project(router, *, pack_manager, get_store):
    @router.get("/{project_id}/packs")
    async def get_project_packs(project_id: str):
        """获取项目已安装的 ConfigPack 列表。"""
        skill_loader = skill_catalog()
        rows = await pack_records.project_records(get_store(), project_id)
        all_packs = {p["name"]: p for p in pack_manager().list()}

        # 预先汇总每个 pack 贡献哪些内置 rule/skill
        pack_rules: dict = {}
        for rid, rcfg in skill_loader.rules.items():
            pk = rcfg.get("pack") or ""
            if pk:
                pack_rules.setdefault(pk, []).append(rid)
        pack_skills: dict = {}
        for sid, scfg in skill_loader.skills.items():
            pk = scfg.get("pack") or ""
            if pk:
                pack_skills.setdefault(pk, []).append(sid)

        result = []
        for row in rows:
            meta = all_packs.get(row["pack_name"], {})
            result.append({
                "id": row["id"],
                "pack_name": row["pack_name"],
                "display_name": meta.get("display_name", row["pack_name"]),
                "description": meta.get("description", ""),
                "tags": meta.get("tags", []),
                "contains": meta.get("contains", []),
                "targets": json.loads(row.get("targets") or "[]"),
                "installed_at": row["installed_at"],
                "enabled_rules": pack_rules.get(row["pack_name"], []),
                "enabled_skills": pack_skills.get(row["pack_name"], []),
            })
        return {"packs": result}

    @router.get("/{project_id}/packs/available")
    async def get_available_packs(project_id: str):
        """获取可安装的 Pack 列表（排除已安装的），附带项目符合率。"""
        installed_names = set(await pack_records.project_names(get_store(), project_id))

        proj = await project_repo.find_trait_column(get_store(), project_id)
        project_traits: list = []
        if proj and proj.get("traits"):
            try:
                project_traits = json.loads(proj["traits"])
            except (ValueError, TypeError):
                pass

        all_packs = pack_manager().list()
        available = []
        for p in all_packs:
            if p["name"] in installed_names:
                continue
            score_info = pack_manager().score(p, project_traits)
            p["match_score"] = score_info["match_score"]
            p["matched_traits"] = score_info["matched_traits"]
            p["is_recommended"] = score_info["is_recommended"]
            available.append(p)

        # 推荐的排前面，同组内按 match_score 降序
        available.sort(key=lambda x: (-x["match_score"], x.get("display_name") or x.get("name", "")))
        return {"packs": available}

    return get_project_packs, get_available_packs


def register_installation(router, *, pack_manager, get_store):
    @router.post("/{project_id}/packs/{pack_name}/install")
    async def install_pack_for_project(project_id: str, pack_name: str):
        """手动安装指定 Pack 到项目。"""

        proj = await project_repo.get_project(get_store(), project_id)
        if not proj:
            raise HTTPException(404, "项目不存在")

        repo_path = proj.get("git_repo_path", "")
        if not repo_path:
            raise HTTPException(400, "项目缺少本地路径，无法安装 Pack")

        return await project_pack_catalog.install(
            get_store(), project_id, proj, repo_path, pack_name, pack_manager(), events.event_manager.publish_to_project,
        )

    @router.delete("/{project_id}/packs/{pack_name}")
    async def uninstall_pack_record(project_id: str, pack_name: str):
        """从记录中移除 Pack（不删除已 copy 的文件，文件归用户所有）。"""
        await pack_records.remove_project_record(get_store(), project_id, pack_name)
        event = await pack_records.append_activity(get_store(), project_id, "remove_pack",
            f"✕ 移除 ConfigPack 记录: {pack_name}（已安装的文件不受影响）", "info")
        await events.event_manager.publish_to_project(project_id, "log_added", event)
        return {"success": True, "note": "记录已移除，已安装的文件不受影响（文件归用户所有）"}

    return install_pack_for_project, uninstall_pack_record
