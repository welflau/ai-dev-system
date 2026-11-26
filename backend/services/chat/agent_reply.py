"""群聊成员答复：同一份模型输出的流式草稿与最终字段。"""
from typing import Any

from pydantic import ConfigDict, TypeAdapter, ValidationError


_OBJECT = TypeAdapter(dict[str, Any], config=ConfigDict(cache_strings=False))


def split_reply(data: object) -> tuple[str, str, list]:
    """分开公开发言、思考和黑板指令；纯文本答复沿用公开发言回退。"""
    if isinstance(data, str):
        return data.strip(), "", []
    if not isinstance(data, dict):
        return "", "", []
    public, thought, writes = (data.get(k) for k in ("public_message", "thought", "blackboard_writes"))
    return (public.strip() if isinstance(public, str) else "",
            thought.strip() if isinstance(thought, str) else "",
            writes if isinstance(writes, list) else [])


class AgentReplyStream:
    """保留原始分片给最终解析；草稿只返回顶层 public_message 的新增正文。"""

    def __init__(self):
        self._parts: list[str] = []
        self._sent = 0
        self._done = False

    @property
    def text(self) -> str:
        return "".join(self._parts)

    def feed(self, chunk: str) -> str:
        self._parts.append(chunk)
        if self._done:
            return ""
        source = self.text.lstrip()
        if source.startswith("```"):
            source = source.partition("\n")[2].lstrip()
        if not source.startswith("{"):
            return ""
        try:
            # “on”只交付已闭合的字符串。一旦正文闭合，后面的黑板等字段无需再扫描。
            public = _OBJECT.validate_json(source, experimental_allow_partial=True).get("public_message")
            if isinstance(public, str):
                self._done = True
            else:
                # 解码器会保留不完整的转义/代理对，下一块到达时再显示对应字符。
                public = _OBJECT.validate_json(source, experimental_allow_partial="trailing-strings").get("public_message")
        except ValidationError:
            return ""
        if not isinstance(public, str) or len(public) <= self._sent:
            return ""
        delta = public[self._sent:]
        self._sent = len(public)
        return delta
