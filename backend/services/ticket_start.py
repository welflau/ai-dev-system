"""直接创建工单后的规范层操作。工单已被取消或派单时，不重复启动规划。"""
import logging

from capability_check import has_openspec
from repositories import projects, tickets
from repositories.ticket_state import transition
from runtime_facade import get_orchestrator, registered_agents

logger = logging.getLogger(__name__)


async def after_create(store, pid, tid, title, description, start):
    try:
        if start == "pending":
            accepted = await transition(
                store, project_id=pid, ticket_id=tid, expected="pending", expected_run=None, target="planning_in_progress",
                agent="Operator", action="start_planning", detail={"message":"直接工单进入规划"}, publish_log=True,
            )
            if accepted:
                await get_orchestrator().process_ticket(pid, tid)
            return
        ticket = await tickets.get_for_project(store, project_id=pid, ticket_id=tid)
        if not ticket or ticket["status"] in {"cancelled", "deployed", "completed", "done", "blocked"}:
            return
        repo = await projects.get_repo_path(store, pid)
        if repo and await has_openspec(pid, repo):
            architect = registered_agents()["ArchitectAgent"]()
            await architect._run_openspec_propose({
                "project_id": pid, "ticket_id": tid, "ticket_title": title,
                "ticket_description": description, "repo_path": repo,
            })
    except Exception:
        logger.warning("直接工单 %s 的规范层钩子失败", tid, exc_info=True)
