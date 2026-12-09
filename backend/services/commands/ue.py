"""Slash commands for the Unreal editor and registered UE actions."""
from typing import Optional
from services.commands import CommandResult


async def _cmd_ue_run(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """在 UE Editor 执行 Python 代码（B-0 Python 桥接）

    支持两种输入：
    1. Python 代码（直接执行）— 含 import/print/unreal 等关键字
    2. 自然语言描述（让 LLM 生成代码再执行）— 不含 Python 关键字
    """
    if not project_id:
        return CommandResult(success=False, output="❌ /ue-run 需要在项目内使用")
    text = args.strip()
    if not text:
        return CommandResult(success=False, output="用法：/ue-run <python code 或自然语言描述>\n例：/ue-run import unreal; print(unreal.SystemLibrary.get_engine_version())\n例：/ue-run 列出关卡所有 Actor")

    # 启发式判断：是否像 Python 代码（含 import/print/unreal/def/class/for/if 中任一关键字）
    looks_like_python = any(kw in text for kw in (
        "import ", "print(", "print ", "unreal", "def ", "class ", "for ", "if ",
        "while ", "with ", "return ", "=", "+", "-", "*", "/",
    ))

    code = text
    if not looks_like_python:
        # 自然语言描述 → 调 LLM 生成 Python 代码
        try:
            from llm_client import llm_client as _llm
            gen_prompt = (
                "你是 UE5 Python 代码生成助手。根据用户的自然语言描述，"
                "生成一段简短、可直接执行的 import unreal Python 代码（不写解释、不带 markdown）。\n"
                f"用户描述：{text}\n\n"
                "只返回 Python 代码本身，不要其他任何内容。"
            )
            generated = await _llm.generate(gen_prompt, max_tokens=1000, temperature=0.2)
            generated = generated.strip()
            if generated.startswith("```python"):
                generated = generated[len("```python"):].lstrip()
            if generated.startswith("```"):
                generated = generated[3:].lstrip()
            if generated.endswith("```"):
                generated = generated[:-3].rstrip()
            if not generated or "import" not in generated:
                return CommandResult(
                    success=False,
                    output=(
                        f"❌ 无法从描述生成 Python 代码\n\n"
                        f"原始输入：{text}\n"
                        f"LLM 返回：\n```\n{generated[:300]}\n```\n\n"
                        f"请直接提供 Python 代码，例如：\n"
                        f"/ue-run import unreal; print(unreal.EditorLevelLibrary.get_all_level_actors().__len__())"
                    ),
                )
            code = generated
        except Exception as _ge:
            return CommandResult(
                success=False,
                output=f"❌ 代码生成失败: {_ge}\n\n请直接提供 Python 代码。",
            )

    # 执行 Python 代码
    from engines.ue_python_bridge import run_python
    result = await run_python(code, project_id=project_id)
    if result["success"]:
        out = result.get("stdout") or result.get("result") or "✅ 执行成功（无输出）"
        header = "✅ 执行成功" if looks_like_python else f"✅ 执行成功（由描述「{text}」生成）"
        return CommandResult(success=True, output=f"{header}\n```python\n{code}\n```\n```\n{out}\n```", data=result)
    else:
        err = result.get("error") or "执行失败"
        return CommandResult(success=False, output=f"❌ {err}\n\n代码：\n```python\n{code}\n```", data=result)


async def _cmd_ue_bp_gen(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """生成 Blueprint（B-1 LLM 生成 + Python 橋接）"""
    if not project_id:
        return CommandResult(success=False, output="❌ /ue-bp-gen 需要在项目内使用")
    if not args.strip():
        return CommandResult(
            success=False,
            output="用法：/ue-bp-gen <描述>\n例：/ue-bp-gen 创建一个波次生成器，每隔5秒在随机位置生成一个敌人",
        )
    from plugins.registry import require_action
    action = require_action("ue_blueprint_gen")
    result = await action.run({"description": args.strip(), "project_id": project_id})
    output = result.message or result.error or ""
    # 附加生成的代碼供用戶查看
    if result.data and result.data.get("generated_code"):
        code = result.data["generated_code"]
        output += f"\n\n**生成的代碼：**\n```python\n{code[:800]}\n```"
    return CommandResult(success=result.success, output=output, data=result.data)


async def _cmd_ue_level(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """生成關卡布局（B-2 LLM 生成 + Python 橋接）"""
    if not project_id:
        return CommandResult(success=False, output="❌ /ue-level 需要在项目内使用")
    if not args.strip():
        return CommandResult(
            success=False,
            output="用法：/ue-level <描述>\n例：/ue-level 8×8地面，四角放燈光，中央出生點，全NavMesh",
        )
    from plugins.registry import require_action
    action = require_action("ue_level_gen")
    result = await action.run({"description": args.strip(), "project_id": project_id})
    output = result.message or result.error or ""
    if result.data and result.data.get("generated_code"):
        code = result.data["generated_code"]
        output += f"\n\n**生成的代碼：**\n```python\n{code[:1000]}\n```"
    return CommandResult(success=result.success, output=output, data=result.data)
