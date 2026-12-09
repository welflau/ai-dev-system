"""Compose SOP stages with counts for the project flow page."""
from repositories import projects as project_repo, requirements as requirement_repo, tickets as ticket_repo
from sop.loader import compose_sop, build_pipeline_stages


async def stage_distribution(db, project_id, project):
    # 解析 traits
    traits = [t for t in project_repo.trait_array(project.get("traits")) if isinstance(t, str)]

    # 组合 SOP（按项目 traits）
    sop_cfg = compose_sop(traits)
    pipeline = build_pipeline_stages(sop_cfg)

    # 各阶段工单数统计
    ticket_rows = await ticket_repo.count_by_status(db, project_id)
    status_count = {r["status"]: r["count"] for r in ticket_rows}
    total_requirements = await requirement_repo.count_for_project(db, project_id)

    # 组装返回结构
    stages = []
    for stage_def in pipeline.get("defs", []):
        in_statuses = stage_def.get("in_statuses") or []
        ticket_cnt = sum(status_count.get(s, 0) for s in in_statuses)
        stages.append({
            "key":         stage_def.get("key", ""),
            "name":        stage_def.get("name", ""),
            "icon":        stage_def.get("icon", ""),
            "description": stage_def.get("description", ""),
            "ticket_count": ticket_cnt,
            "in_statuses": in_statuses,
            "sop_stages":  stage_def.get("sop_stages", []),
        })

    # 激活的 fragments（compose_sop 存在 composed_from_fragments 字段）
    fragments = sop_cfg.get("composed_from_fragments") or [] if isinstance(sop_cfg, dict) else []

    return {
        "project_id": project_id,
        "project_name": project.get("name", ""),
        "traits": traits,
        "total_requirements": total_requirements,
        "total_tickets": sum(status_count.values()),
        "stages": stages,
        "active_fragments": fragments,
        "sop_name": sop_cfg.get("name", "") if isinstance(sop_cfg, dict) else "",
    }
