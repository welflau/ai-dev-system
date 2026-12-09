"""时间生成与解析。旧 SQLite 列保存本地无偏移时间；对外协议可明确使用 UTC。"""
from datetime import datetime, timezone, tzinfo


def wall_now(zone: tzinfo | None = None) -> datetime:
    """无参数保持历史本地墙上时间；指定时区时返回带偏移的时间。"""
    return datetime.now(zone)


def utc_now() -> datetime:
    return wall_now(timezone.utc)


def parse_time(value: str) -> datetime:
    """接受 ISO 的本地、带偏移和 Z 格式，保留是否声明时区的信息。"""
    return datetime.fromisoformat(value.strip())


def elapsed_seconds(value: str, *, now: datetime | None = None) -> float:
    """带偏移的时间使用真实瞬间；无偏移的历史时间遵循本地时区。"""
    start = parse_time(value)
    if start.tzinfo is None and now is not None and now.tzinfo is not None:
        start = start.replace(tzinfo=now.tzinfo)
    # timestamp() 对无时区输入按系统在该日期的本地规则转换，跨 DST 也可比较。
    return (now if now is not None else utc_now()).timestamp() - start.timestamp()


def minutes_since(value: str) -> int:
    try:
        return max(0, int(elapsed_seconds(value) / 60))
    except (ValueError, TypeError, AttributeError, OverflowError, OSError):
        return -1
