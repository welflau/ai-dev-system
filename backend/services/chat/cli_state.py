"""进程内 CLI 任务：显示记录与本进程实际托管的子进程分开，按项目查找。"""
from dataclasses import dataclass, field


@dataclass
class CliState:
    tasks: dict = field(default_factory=dict)
    processes: dict = field(default_factory=dict)
    owners: dict = field(default_factory=dict)
    ports: dict = field(default_factory=dict)

    def managed(self, owner, tid):
        if self.owners.get(tid) == owner:
            return self.processes.get(tid)
        return None

    def forget(self, tid):
        self.processes.pop(tid, None)
        self.owners.pop(tid, None)
        self.ports.pop(tid, None)

    def for_port(self, owner, port):
        if not port:
            return None
        for tid, p in self.ports.items():
            proc = self.managed(owner, tid)
            if p == port and proc is not None and proc.returncode is None:
                return {"task_id": tid, "title": self.tasks.get(tid, {}).get("title", "")}
        return None


state = CliState()
