"""按甘特图顺序读取里程碑、需求和工单。"""


async def project_rows(store, project_id):
    # 查询里程碑
    milestones = await store.fetch_all(
        "SELECT * FROM milestones WHERE project_id = ? ORDER BY sort_order, created_at",
        (project_id,),
    )

    # 查询所有需求
    requirements = await store.fetch_all(
        "SELECT * FROM requirements WHERE project_id = ? ORDER BY created_at ASC",
        (project_id,),
    )

    # 查询所有工单
    all_tickets = await store.fetch_all(
        "SELECT * FROM tickets WHERE project_id = ? ORDER BY sort_order, created_at ASC",
        (project_id,),
    )
    return milestones, requirements, all_tickets
