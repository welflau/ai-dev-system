"""项目的自动 Git 权限。显式的用户 Git 操作不使用这套默认值。"""
from dataclasses import dataclass
from pathlib import Path


class DeliveryConflict(RuntimeError):
    """无法确认产物归属；保留用户工作区，交回工单处理。"""


@dataclass(frozen=True)
class GitPolicy:
    workflow: str
    push: bool = False

    @property
    def managed(self):
        return self.workflow == "managed"

    @property
    def commits(self):
        return self.workflow != "manual"

    def fields(self):
        return {"git_workflow": self.workflow, "git_auto_push": int(self.push),
                "mode": "auto" if self.commits else "manual"}


def policy_for(project):
    if not project:
        return GitPolicy("manual")
    workflow = project.get("git_workflow")
    if workflow is None:  # legacy rows, do not rewrite their settings on read
        workflow = "manual" if project.get("mode") == "manual" else "managed"
    if workflow not in ("manual", "local", "managed"):
        return GitPolicy("manual")
    push = project.get("git_auto_push")
    return GitPolicy(workflow, workflow != "manual" and (workflow == "managed" if push is None else bool(push)))


def new_policy(path, remote="", *, manual=False):
    existing = Path(path).is_dir() and next(Path(path).iterdir(), None) is not None
    return GitPolicy("manual" if manual or existing or remote else "local")


async def project_policy(store, project_id):
    from repositories.projects import get_project
    return policy_for(await get_project(store, project_id))
