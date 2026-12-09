"""聊天命令和助手动作共享的进程内会话开关。"""
from typing import Any, Dict


# 全局 session flags 存儲（內存，重啟清零）
# key: session_id → dict of flags
_SESSION_FLAGS: Dict[str, Dict[str, Any]] = {}

# 默認值
_FLAG_DEFAULTS: Dict[str, Any] = {
    "compaction":    True,
    "nudge":         True,
    "verbose":       False,
    "max_turns":     50,
    "budget_tokens": 300_000,
    "thinking_mode": "adaptive",   # A-2: adaptive / on / off
    "thinking_budget": 8000,       # A-2: thinking token 预算（API 要求 >= 1024）
}

# 合法值範圍
_FLAG_VALIDATORS = {
    "compaction":    lambda v: v in (True, False, "on", "off", "true", "false", "1", "0"),
    "nudge":         lambda v: v in (True, False, "on", "off", "true", "false", "1", "0"),
    "verbose":       lambda v: v in (True, False, "on", "off", "true", "false", "1", "0"),
    "max_turns":     lambda v: isinstance(v, (int, str)) and 1 <= int(v) <= 200,
    "budget_tokens": lambda v: isinstance(v, (int, str)) and 10_000 <= int(v) <= 2_000_000,
    "thinking_mode": lambda v: str(v).lower() in ("adaptive", "on", "off", "enabled", "disabled"),
    "thinking_budget": lambda v: isinstance(v, (int, str)) and 1024 <= int(v) <= 100_000,
}


def _parse_bool(v) -> bool:
    if isinstance(v, bool):
        return v
    return str(v).lower() in ("on", "true", "1", "yes")


def _parse_value(key: str, raw):
    """把字符串值轉為對應類型"""
    if key in ("compaction", "nudge", "verbose"):
        return _parse_bool(raw)
    if key in ("max_turns", "budget_tokens", "thinking_budget"):
        return int(raw)
    if key == "thinking_mode":
        v = str(raw).lower()
        # 归一化：on/enabled → "on"，off/disabled → "off"
        if v in ("on", "enabled", "true", "1"):
            return "on"
        if v in ("off", "disabled", "false", "0"):
            return "off"
        return "adaptive"
    return raw


def get_session_flag(session_id: str, key: str) -> Any:
    """讀取 session flag，不存在時返回默認值"""
    return _SESSION_FLAGS.get(session_id, {}).get(key, _FLAG_DEFAULTS.get(key))


def get_all_session_flags(session_id: str) -> Dict[str, Any]:
    """讀取所有 session flags（含默認值）"""
    base = dict(_FLAG_DEFAULTS)
    base.update(_SESSION_FLAGS.get(session_id, {}))
    return base
