from fastapi import HTTPException
from pydantic import BaseModel, Field

from events import event_manager
from optional_effects import best_effort
from repositories import ticket_trash


class TicketSelection(BaseModel):
    ticket_ids: list[str] = Field(min_length=1, max_length=200)


def register(router, get_store):
    path = "/api/projects/{project_id}/ticket-trash"

    @router.get(path)
    async def list_trash(project_id: str, candidates: bool = False):
        try:
            return {"tickets": await ticket_trash.list_items(get_store(), project_id, candidates=candidates)}
        except ticket_trash.TrashConflict as exc:
            raise HTTPException(409, str(exc)) from exc

    async def change(pid, body, restore):
        try:
            logs = await ticket_trash.move(get_store(), pid, list(dict.fromkeys(body.ticket_ids)), restore=restore)
        except ticket_trash.TrashConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        for log in logs:
            with best_effort("trash ticket status notification"):
                await event_manager.publish_to_project(pid, "ticket_status_changed", {
                    "ticket_id": log["ticket_id"], "from": log["from_status"], "to": log["to_status"], "agent": "Operator"})
        return {"ticket_ids": [log["ticket_id"] for log in logs]}

    @router.post(path)
    async def trash_tickets(project_id: str, body: TicketSelection):
        return await change(project_id, body, False)

    @router.post(path + "/restore")
    async def restore_tickets(project_id: str, body: TicketSelection):
        return await change(project_id, body, True)
