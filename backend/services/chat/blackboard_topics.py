"""在一块群聊黑板内切换话题。持久化、模型调用和 SSE 事件由调用方负责。"""
import re

from utils import now_iso

WRITABLE_SECTIONS = ("facts", "proposals", "open_questions", "decisions", "artifacts")
_SNAPSHOT_SECTIONS = (*WRITABLE_SECTIONS, "summary")
_MAX_ARCHIVED_TOPICS = 8


def _archive_current(board: dict) -> None:
    if not board.get("goal") and not any(board.get(key) for key in _SNAPSHOT_SECTIONS):
        return
    node = {
        "title": board.get("topic", ""), "goal": board.get("goal"), "archived_at": now_iso(),
        **{key: board.get(key, []) for key in _SNAPSHOT_SECTIONS},
    }
    nodes = board.setdefault("topic_nodes", [])
    nodes.append(node)
    del nodes[:-_MAX_ARCHIVED_TOPICS]
    board["goal"] = None
    for key in _SNAPSHOT_SECTIONS:
        board[key] = []


def _title_pairs(title: str) -> set[str]:
    cleaned = re.sub(r"[^\u4e00-\u9fa5a-z0-9]", "", title.lower())
    return {cleaned[i:i + 2] for i in range(len(cleaned) - 1)}


def _find_topic_index(nodes: list, title: str) -> int | None:
    if not title:
        return None
    for i, node in enumerate(nodes):
        if node.get("title") == title:
            return i
    pairs = _title_pairs(title)
    if not pairs:
        return None
    best, best_score = None, 0.0
    for i, node in enumerate(nodes):
        other = _title_pairs(node.get("title") or "")
        score = len(pairs & other) / len(pairs | other)
        if score > best_score:
            best, best_score = i, score
    return best if best_score >= 0.5 else None


def apply_topic_route(board: dict, route: dict | None, message: str, participants: list[str],
                      *, force_new: bool = False) -> str:
    """应用一次 PM 话题判断，并返回实际发生的 continue、resume 或 new。"""
    route = route or {}
    relation = route.get("topic_relation") or "continue"
    if force_new or not board.get("topic") or not board.get("goal"):
        relation = "new"

    if relation == "resume":
        nodes = board.get("topic_nodes") or []
        index = _find_topic_index(nodes, route.get("topic_title") or "")
        if index is not None:
            # 先空出选中分支的位置，满八项时不会误删无关的最早分支。
            node = nodes.pop(index)
            _archive_current(board)
            board["topic"] = node.get("title") or board.get("topic") or ""
            board["goal"] = node.get("goal")
            for key in _SNAPSHOT_SECTIONS:
                board[key] = list(node.get(key) or [])
            return "resume"
        relation = "new"

    if relation == "new":
        _archive_current(board)
        board["topic"] = (route.get("topic_title") or message)[:80]
        board["goal"] = {
            "goal": route.get("goal") or message[:80],
            "acceptance_criteria": route.get("acceptance_criteria") or [],
            "participants": route.get("participants") or participants,
        }
    return relation
