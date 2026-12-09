"""历史工单验证接口。保留导入入口；未在主应用注册此路由。"""
from typing import Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from database import db
from events import event_manager
from models import TicketStatus
from repositories import tickets, verification as records

router = APIRouter()


class TicketVerification(BaseModel):
    approved: bool
    verified_by: str
    notes: Optional[str] = None


async def _ticket(ticket_id):
    ticket = await tickets.get_by_id(db, ticket_id)
    if not ticket:
        raise HTTPException(404, "工单不存在")
    return ticket


@router.get("/tickets/{ticket_id}/verification")
async def get_ticket_verification(ticket_id: str):
    ticket = await _ticket(ticket_id)
    return {"ticket_id":ticket_id, "current_status":ticket["status"],
            **{k:ticket.get(k) for k in ("verification_status","verified_by","verification_date","verification_notes")},
            "history":await records.history(db, ticket["project_id"], ticket_id)}


# 只保留旧协议明确指定且当前仍存在的转换。原协议另有验收中、部署完成等枚举；
# 当前代码没有这些枚举，不能以类似名称替代再写入数据库。
def _get_next_status_after_approval(current_status: TicketStatus) -> Optional[TicketStatus]:
    return {TicketStatus.DEVELOPMENT_DONE:TicketStatus.REVIEW_IN_PROGRESS,
            TicketStatus.REVIEW_IN_PROGRESS:TicketStatus.TESTING_IN_PROGRESS}.get(current_status)


def _get_rollback_status_after_rejection(current_status: TicketStatus) -> Optional[TicketStatus]:
    return {TicketStatus.DEVELOPMENT_DONE:TicketStatus.DEVELOPMENT_IN_PROGRESS,
            TicketStatus.REVIEW_IN_PROGRESS:TicketStatus.DEVELOPMENT_IN_PROGRESS,
            TicketStatus.TESTING_DONE:TicketStatus.TESTING_IN_PROGRESS}.get(current_status)


@router.post("/tickets/{ticket_id}/verify")
async def verify_ticket(ticket_id: str, verification: TicketVerification):
    ticket = await _ticket(ticket_id)
    state = ticket.get("verification_status")
    if not state or state == "pending":
        raise HTTPException(400, "工单当前无需验证")
    if state in ("approved","rejected"):
        raise HTTPException(409, "本次工单验证已处理")
    target = (_get_next_status_after_approval if verification.approved else _get_rollback_status_after_rejection)(ticket["status"])
    if target is None:
        raise HTTPException(409, "当前工单状态没有可用的旧版验证转换")
    if not await records.decide(db, ticket, approved=verification.approved, target=target.value,
                                reviewer=verification.verified_by, notes=verification.notes):
        raise HTTPException(409, "验证期间工单或执行批次已变化")
    payload = {"ticket_id":ticket_id,"approved":verification.approved,"new_status":target.value,"verified_by":verification.verified_by}
    if not verification.approved:
        payload["reason"] = verification.notes
    await event_manager.publish_to_project(ticket["project_id"], "ticket_verified", payload)
    return {"status":"success","ticket_id":ticket_id,"approved":verification.approved,"new_status":target.value}


@router.get("/tickets/pending-verification")
async def get_pending_verification_tickets(project_id: str):
    rows = await records.pending_or_recent(db, project_id)
    return {"tickets":rows,"total":len(rows)}
