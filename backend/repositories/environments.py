"""部署环境的持久化状态，所有更新都限定在项目和环境类型。"""


async def for_project(store, project_id):
    rows = await store.fetch_all(
        "SELECT * FROM project_environments WHERE project_id = ? ORDER BY env_type", (project_id,),
    )
    return {row["env_type"]: dict(row) for row in rows}


async def mark_inactive(store, project_id, env_type):
    await store.execute(
        "UPDATE project_environments SET status = 'inactive' WHERE project_id = ? AND env_type = ?",
        (project_id, env_type),
    )


async def record_branch(store, project_id, env_type, branch):
    await store.execute(
        "UPDATE project_environments SET branch = ? WHERE project_id = ? AND env_type = ?",
        (branch, project_id, env_type),
    )


async def running_ids(store):
    return await store.fetch_all(
        "SELECT id FROM project_environments WHERE status = 'running'",
    )


async def deactivate_running(store):
    return await store.execute(
        "UPDATE project_environments SET status = 'inactive' WHERE status = 'running'",
    )
