"""轮询恢复成功后，再处理运行中的 CLI 及审计通知。"""
import logging

import llm_client
from orchestration.ticket_log import mirror_log
from repositories import poll_recovery
from repositories.ticket_state import publish_log

logger = logging.getLogger(__name__)


async def recover(store, row, target, action, message, extra, *, stop_cli=False):
    log = await poll_recovery.commit(store, row, target, action, {"message": message, **extra})
    if log is None:
        return False
    if stop_cli:
        try:
            await llm_client.abort_ticket_cli(row["id"])
        except Exception:
            logger.warning("工单 %s 已回退，停止旧 CLI 失败", row["id"], exc_info=True)
    await publish_log(row["project_id"], log)
    await mirror_log(log["requirement_id"], row["id"], "Orchestrator", action, row["status"], target, message, extra)
    return True
