"""聊天消息在 HTTP 响应中共用的存储字段转换。"""
import json


def decode_message(row: dict) -> dict:
    msg = dict(row)
    msg["images"] = json.loads(msg.pop("images_json", None) or "[]")
    msg["thinking"] = json.loads(msg.pop("thinking_json", None) or "null") or []
    raw = msg.get("action_result")
    if isinstance(raw, str) and raw:
        try:
            msg["action_result"] = json.loads(raw)
        except (ValueError, RecursionError):
            pass  # 历史纯文本结果按原值返回。
    return msg
