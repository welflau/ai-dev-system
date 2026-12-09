"""fragment trait/ticket_type 匹配纯函数 —— P2 拆环叶子模块。

原先 ``_fragment_matches`` 定义在 ``sop.loader``，``sop.workflow_composer``
为了复用它反过来 import ``sop.loader``，与 ``sop.loader → sop.workflow_composer``
（取 compose_workflow_stages）构成双向环。抽到本叶子模块后两边都单向依赖它。

片段的 trait 匹配使用 L0 公共规则；此处追加工单类型条件。
"""
from __future__ import annotations

from project_traits import matches
from typing import Dict, Optional, Set


def _fragment_matches(
    frag: Dict,
    traits_set: Set[str],
    ticket_type: Optional[str],
) -> bool:
    """单个 fragment 是否适用当前 (traits, ticket_type)"""
    if not matches(frag.get("required_traits"), traits_set):
        return False

    rtt = frag.get("required_ticket_type")
    if rtt:
        if ticket_type is None:
            return False
        # 兼容两种格式：字符串 "feature" 或对象 {any_of: [...]}
        if isinstance(rtt, str):
            if ticket_type != rtt:
                return False
        else:
            any_of = rtt.get("any_of") or []
            none_of = rtt.get("none_of") or []
            if any_of and ticket_type not in any_of:
                return False
            if none_of and ticket_type in none_of:
                return False
    return True
