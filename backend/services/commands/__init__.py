"""斜杠命令统一返回类型。"""
from typing import Any, Dict, List, Optional

from pydantic import BaseModel


class CommandResult(BaseModel):
    success: bool
    output: str = ""
    data: Optional[Dict[str, Any]] = None
    sse_events: List[Dict[str, Any]] = []  # 可选：额外 SSE 事件给前端
