"""Join a recorded model reply to its dispatch; never infer delegation from message order."""
from collections import Counter, defaultdict

from ticket_stages import running_stage_id, stage_is_failed, stage_is_ready


def _action(row):
    skill = row.get("skill_id")
    skill_action = "skill_" + skill.replace("-", "_") if isinstance(skill, str) and skill else None
    if isinstance(row.get("task_action"), str) and row["task_action"]:
        return row["task_action"] if not skill_action or skill_action == row["task_action"] else None
    return skill_action


class AssignmentIndex:
    def __init__(self, ticket, transitions):
        self.ticket = ticket
        self.runs = defaultdict(list)
        self.legacy = defaultdict(list)
        starts = Counter((r["agent_type"], r["to_status"]) for r in transitions if r["action"] == "assign")
        for i, start in enumerate(transitions):
            if start["action"] != "assign" or not start["agent_type"]:
                continue
            end = transitions[i+1] if i+1 < len(transitions) else None
            if end and end["from_status"] != start["to_status"]:
                continue  # Discontinuous history, e.g. a rewind with missing logs.
            run_id = start["run_id"]
            if run_id:
                self.runs[run_id].append((start, end, i+2 == len(transitions)))
            elif (end and end["agent_type"] == start["agent_type"] and not end["run_id"]
                  and starts[start["agent_type"], start["to_status"]] == 1
                  and end["action"] in {"complete", "blocked"}):
                # Old skills did not record run IDs. Require a unique stage, the result's
                # explicit skill/action identity, and the *whole* call within that attempt.
                action = _action(end)
                if action and action == "skill_" + (running_stage_id(start["to_status"]) or ""):
                    self.legacy[start["agent_type"], action].append((start, end, i+2 == len(transitions)))

    def for_reply(self, conv):
        agent, action, rid = conv["agent_type"], conv["action"], conv["dispatch_run_id"]
        matches = self.runs.get(rid, ()) if rid else self.legacy.get((agent, action), ())
        if len(matches) != 1:
            return []
        start, end, last = matches[0]
        if start["ticket_id"] != conv["ticket_id"] or agent != start["agent_type"]:
            return []
        if rid:
            if _action(start) != action:
                return []
            if end and end["run_id"] != rid:
                # A manual reset/cancel can terminate an attempt without an agent result.
                return []
        elif not (start["created_at"] <= (conv.get("started_at") or "")
                  <= conv["created_at"] <= end["created_at"]):
            return []
        if end is None:
            if not rid or self.ticket.get("active_run_id") != rid or self.ticket["status"] != start["to_status"]:
                return []
            state = "running"
        else:
            target = end["to_status"]
            current = last and self.ticket["status"] == target
            if target == "blocked" or stage_is_failed(target):
                state = "blocked" if current else "past_blocked"
            elif stage_is_ready(target):
                state = "waiting" if current else "past_review"
            elif end["action"] == "complete" or target.endswith(("_done", "_passed")) or target == "done":
                state = "done"
            else:
                state = "ended"
        return [{"ticket_id": start["ticket_id"], "log_id": start["id"],
                 "agent": agent, "action": action, "state": state}]
