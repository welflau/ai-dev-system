"""为文本对话渲染工具说明。"""
import json as _json
def _tools_to_action_protocol(tools: list) -> str:
    """将 tool schemas 转换为 [ACTION:xxx] 文本协议说明，注入 CLI 降级时的 system prompt。

    让不支持原生 tool_use 的模型（DeepSeek、Gemini 等）也能通过文本格式触发 Action。
    格式与现有 QueryEngine 解析器对齐：[ACTION:NAME]\n{JSON}\n[/ACTION]
    """
    if not tools:
        return ""

    lines = [
        "## 内置指令协议（重要）",
        "",
        "以下是系统内置指令。当触发条件满足时，**在回复末尾直接输出对应文本块**，",
        "系统会自动解析并执行——这不是外部工具调用，就是普通文本，你直接写在回复里即可。",
        "",
        "格式（严格遵守，区分大小写）：",
        "```",
        "[ACTION:指令名]",
        '{"参数名": "参数值"}',
        "[/ACTION]",
        "```",
        "",
        "**重要**：不要说「调用工具」「工具不可用」，直接写文本指令块即可。",
        "",
        "### 可用指令",
        "",
    ]

    for tool in tools:
        name = tool.get("name", "").upper()
        desc = tool.get("description", "")
        schema = tool.get("input_schema", {})
        props = schema.get("properties", {})
        required = schema.get("required", [])

        # 构造参数说明
        param_lines = []
        example_obj = {}
        for prop_name, prop_info in props.items():
            prop_enum = prop_info.get("enum", [])
            req_mark = "必填" if prop_name in required else "可选"
            if prop_enum:
                param_lines.append(f'  - `{prop_name}`（{req_mark}）：{" | ".join(prop_enum)}')
                example_obj[prop_name] = prop_enum[0]
            else:
                param_lines.append(f'  - `{prop_name}`（{req_mark}）：{prop_info.get("description", "")}')
                example_obj[prop_name] = "..."

        example_json = _json.dumps(example_obj, ensure_ascii=False)

        lines.append(f"**{name}**：{desc}")
        lines.extend(param_lines)
        lines.append(f"  示例：")
        lines.append(f"  ```")
        lines.append(f"  [ACTION:{name}]")
        lines.append(f"  {example_json}")
        lines.append(f"  [/ACTION]")
        lines.append(f"  ```")
        lines.append("")

    lines += [
        "### 触发时机",
        "- 用户明确说要新增功能/需求（「帮我做…」「创建一个…」「新增…」「我需要…功能」）→ 输出 `CONFIRM_REQUIREMENT` 指令块",
        "- 用户描述 Bug/报错/崩溃/功能异常 → 输出 `CONFIRM_BUG` 指令块",
        "- 用户要新建项目且 platform+category 已明确（「新建项目」「做个 H5 游戏」）→ 输出 `CONFIRM_PROJECT` 指令块",
        "- 用户说「安装 UCP」「部署 UnrealClientProtocol」「装一下 UCP 插件」→ 先走本地 `INSTALL_UCP` / `deploy_ucp.py`；**仅本地失败后再** WebSearch",
        "- 其他指令按各自描述中的时机使用",
        "- **纯问答、解释代码、讨论方案时不输出任何指令块**",
        "- **每次回复最多输出一个指令块，放在回复末尾**",
        "- **绝对不要说「工具不可用」「无法调用」——直接写文本指令块**",
    ]

    return "\n".join(lines)
