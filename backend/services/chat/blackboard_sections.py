"""群聊黑板的五个可写分区，以及供参与者和 PM 阅读的文本快照。"""
from utils import now_iso

WRITABLE_SECTIONS = ("facts", "proposals", "open_questions", "decisions", "artifacts")


def apply_board_writes(board: dict, agent: str, writes: object) -> set[str]:
    """按顺序应用有效操作，返回本批实际发生过增删的分区。"""
    changed: set[str] = set()
    if not isinstance(writes, list):
        return changed
    for write in writes:
        if not isinstance(write, dict):
            continue
        section, content, op = write.get("section"), write.get("content"), write.get("op")
        if op is None:
            op = "add"
        if not isinstance(section, str) or not isinstance(content, str) or not isinstance(op, str):
            continue
        section, content, op = section.strip(), content.strip(), op.strip().lower() or "add"
        if section not in WRITABLE_SECTIONS or op not in ("add", "remove"):
            continue
        prefix = f"[{agent}]"
        if content.startswith(prefix):
            content = content[len(prefix):].lstrip("：: ，, ")
        if not content:
            continue

        entries = board.get(section, [])
        if not isinstance(entries, list):
            continue  # 保留格式不符的历史分区，不覆盖它。
        if op == "remove":
            kept = [e for e in entries if not (isinstance(e, dict) and e.get("content") == content)]
            if len(kept) == len(entries):
                continue
            board[section] = kept
        else:
            if any(isinstance(e, dict) and e.get("agent") == agent and e.get("content") == content for e in entries):
                continue
            board.setdefault(section, []).append({"agent": agent, "content": content, "ts": now_iso()})
        changed.add(section)
    return changed


def board_snapshot_text(board: dict) -> str:
    lines = [f"主题：{board.get('topic', '')}"]
    for section in WRITABLE_SECTIONS:
        entries = board.get(section)
        if not isinstance(entries, list):
            continue
        items = [f"  - [{entry.get('agent', '?')}] {entry.get('content', '')}" for entry in entries
                 if isinstance(entry, dict)]
        if items:
            lines.extend((f"{section}:", *items))
    return "\n".join(lines)
