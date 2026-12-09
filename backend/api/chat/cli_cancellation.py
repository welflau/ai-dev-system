"""按会话范围取消 CLI 任务。"""



def register_project(router, cancel):
    @router.post("/cli-tasks/{task_id}/cancel")
    async def cancel_cli_task(project_id: str, task_id: str):
        """停止项目聊天里的 CLI / 常驻后台命令。"""
        return await cancel(task_id, project_id)

    return cancel_cli_task


def register_global(router, cancel):
    @router.post("/cli-tasks/{task_id}/cancel")
    async def global_cancel_cli_task(task_id: str):
        """停止全局聊天里的 CLI / 常驻后台命令。"""
        return await cancel(task_id, "")

    return global_cancel_cli_task
