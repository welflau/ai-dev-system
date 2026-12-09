"""群聊黑板快照：以项目和会话为单位恢复、保存。"""
from repositories import chat_boards as chat_boards_repo
import json

from database import db
from utils import now_iso


def empty_blackboard(session_id: str, project_id: str, topic: str) -> dict:
    return {
        "session_id": session_id, "project_id": project_id, "version": 0, "topic": topic,
        "goal": None, "topic_nodes": [], "summary": [], "facts": [], "proposals": [],
        "open_questions": [], "decisions": [], "artifacts": [],
    }


async def load_blackboard(project_id: str, session_id: str) -> dict | None:
    row = await chat_boards_repo.snapshot(db, project_id, session_id)
    if not row:
        return None
    try:
        board = json.loads(row["state_json"])
    except (ValueError, TypeError, RecursionError):
        return None
    if not isinstance(board, dict) or board.get("project_id") != project_id or board.get("session_id") != session_id:
        return None
    return board


async def save_blackboard(board: dict) -> None:
    version = board.get("version", 0) + 1
    state = json.dumps({**board, "version": version}, ensure_ascii=False)
    async with db.write_transaction() as conn:
        await chat_boards_repo.save_in_transaction(conn, board["session_id"], board["project_id"], state, version, now_iso())
    board["version"] = version
