"""两种协议共用的工具格式与模型能力判断；无运行时依赖。"""
from typing import Dict, List

# J-3: 支持 Extended Thinking 的模型（需 Anthropic API 兼容）
_THINKING_CAPABLE_MODELS = {
    "claude-3-7-sonnet",
    "claude-opus-4",
    "claude-sonnet-4",   # claude-sonnet-4-5 / 4-6 及后续版本
}

def _model_supports_thinking(model_id: str) -> bool:
    """判断模型是否支持 Extended Thinking（前缀匹配）"""
    mid = (model_id or "").lower()
    return any(mid.startswith(m) or m in mid for m in _THINKING_CAPABLE_MODELS)


def schemas_to_openai_tools(schemas: List[Dict]) -> List[Dict]:
    """将 Anthropic tool schema 格式转换为 OpenAI function calling 格式"""
    tools = []
    for s in schemas:
        tools.append({
            "type": "function",
            "function": {
                "name": s["name"],
                "description": s["description"],
                "parameters": s["input_schema"],
            },
        })
    return tools
