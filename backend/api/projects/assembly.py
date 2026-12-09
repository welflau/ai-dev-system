"""Preview an assembled project pipeline without saving configuration."""
from typing import List, Optional
from fastapi import APIRouter
from pydantic import BaseModel, Field
from services import project_assembly
from project_traits import matches

router = APIRouter()


class PreviewAssemblyRequest(BaseModel):
    traits: List[str] = Field(default_factory=list, description="项目 traits 列表")
    ticket_type: Optional[str] = Field(default=None, description="工单类型（可选）：feature/bug-fix/...")
    include_rules: bool = Field(default=True, description="是否在 skills 预览里列出 alwaysApply 的 rules")


def _match_traits_cfg(match_cfg, traits_list: List[str]) -> bool:
    return matches(match_cfg, set(traits_list))


@router.post("/preview-assembly")
async def preview_assembly(req: PreviewAssemblyRequest):
    return project_assembly.preview(req.traits, req.ticket_type, req.include_rules)
