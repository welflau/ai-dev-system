"""Project UE settings, registered with the caller's database provider."""
from typing import Optional
from fastapi import HTTPException
from pydantic import BaseModel
from repositories import projects as project_repo
from utils import now_iso


class UEConfigRequest(BaseModel):
    ue_engine_path: Optional[str] = None
    ue_engine_version: Optional[str] = None
    ue_engine_type: Optional[str] = None         # "launcher" | "source_build"
    uproject_path: Optional[str] = None
    ue_target_name: Optional[str] = None
    ue_target_platform: Optional[str] = None
    ue_target_config: Optional[str] = None


def register_ue_config(router, get_store):
    @router.get("/{project_id}/ue-config")
    async def get_project_ue_config(project_id: str):
        """获取项目的 UE 配置字段（Phase B 持久化的字段）。"""
        row = await project_repo.get_project(get_store(), project_id)
        if not row:
            raise HTTPException(404, "项目不存在")

        # 判断是不是 UE 项目（有 engine:ue* trait）
        is_ue = any(isinstance(t, str) and t.startswith("engine:ue") for t in project_repo.trait_array(row.get("traits")))

        return {
            "project_id": row["id"],
            "project_name": row["name"],
            "is_ue_project": is_ue,
            "ue_engine_path": row.get("ue_engine_path"),
            "ue_engine_version": row.get("ue_engine_version"),
            "ue_engine_type": row.get("ue_engine_type"),
            "uproject_path": row.get("uproject_path"),
            "ue_target_name": row.get("ue_target_name"),
            "ue_target_platform": row.get("ue_target_platform") or "Win64",
            "ue_target_config": row.get("ue_target_config") or "Development",
        }


    @router.patch("/{project_id}/ue-config")
    async def update_project_ue_config(project_id: str, req: UEConfigRequest):
        """更新项目的 UE 配置字段（按需更新，None 字段跳过）。"""
        if not await project_repo.project_exists(get_store(), project_id):
            raise HTTPException(404, "项目不存在")

        # 仅更新非 None 字段
        updates = {
            k: v for k, v in req.model_dump().items()
            if v is not None
        }
        if not updates:
            return {"message": "无变更"}

        updates["updated_at"] = now_iso()
        await project_repo.update_fields(get_store(), project_id, updates)
        return {"message": "UE 配置已更新", "updated_fields": list(updates.keys())}

    return get_project_ue_config, update_project_ue_config
