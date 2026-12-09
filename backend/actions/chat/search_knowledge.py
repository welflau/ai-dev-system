"""
SearchKnowledgeAction — 搜索项目知识库和全局知识库文档

两条入口：
1. 聊天工具：模型主动调用 search_knowledge
2. Agent 报错流程（自动，不依赖模型自觉）：
   QueryEngine 工具失败 / 工单 blocked 诊断 / Dev 重试 / 关键 TOOL_ERROR 告警
   → lookup_error_playbook() 先查知识库，再进入下一步

基于 SQLite FTS5 trigram 索引，支持中英文关键词检索。
"""
from __future__ import annotations

from typing import Any, Dict

from actions.base import ActionBase, ActionResult
from knowledge_search import (
    SKIP_ERROR_LOOKUP_TOOLS, build_error_search_query, compact_knowledge_hits,
    format_playbooks_for_llm, lookup_error_playbook, lookup_knowledge,
)

# 保留原有入口；新调用方直接使用共享检索模块。
__all__ = [
    "SearchKnowledgeAction", "SKIP_ERROR_LOOKUP_TOOLS", "build_error_search_query",
    "compact_knowledge_hits", "format_playbooks_for_llm", "lookup_error_playbook",
    "lookup_knowledge",
]


class SearchKnowledgeAction(ActionBase):

    @property
    def name(self) -> str:
        return "search_knowledge"

    @property
    def description(self) -> str:
        return "搜索项目知识库和全局知识库文档"

    @property
    def tool_schema(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": (
                "搜索项目知识库文档，查找已有的规范、设计说明、版本更新、已知错误修复方法。\n"
                "当遇到以下情况时主动调用：\n"
                "· 用户询问版本更新内容（如 v0.19 做了什么）\n"
                "· 用户询问某个功能的设计方案或开发日志\n"
                "· 不确定某个 API / 类型 / 模块的用法\n"
                "· 编译或运行时出现错误，想查是否有历史解决方案\n"
                "支持关键词搜索，例如：'v0.19'、'知识库'、'UE 编译错误'、'Hermes'"
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "搜索关键词，如 'v0.19' 或 'UE 编译错误'",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "返回结果数量，默认 3，最多 8",
                        "default": 3,
                    },
                },
                "required": ["query"],
            },
        }

    async def run(self, context: Dict[str, Any]) -> ActionResult:
        query = (context.get("query") or "").strip()
        project_id = context.get("project_id")
        limit = min(int(context.get("limit") or 3), 8)

        if not query:
            return ActionResult(success=False, error="query 不能为空")

        results = await lookup_knowledge(query, project_id, limit)
        if not results:
            return ActionResult(success=True, data={
                "query": query,
                "results": [],
                "message": f"知识库中未找到与「{query}」相关的内容",
            })

        return ActionResult(success=True, data={
            "query": query,
            "results": results,
            "count": len(results),
            "citation_hint": "列举文档时请用 results[].cite 里的 Markdown 链接（如 [标题](ads-kb:123)），用户可点击打开",
        })
