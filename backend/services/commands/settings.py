"""思考模式、模型设置和审查开关的斜杠命令。"""
from typing import Optional

from services.commands import CommandResult


async def _cmd_think(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """切换 thinking 模式"""
    mode = args.strip().lower()
    session_id = context.get("session_id", "default")
    valid = {"on", "off", "adaptive"}
    if mode not in valid:
        return CommandResult(
            success=False,
            output=f"用法：/think <on|off|adaptive>\n当前有效值：{', '.join(sorted(valid))}",
        )
    # 通过 Feature Flags 设置
    from session_flags import _SESSION_FLAGS
    mapping = {"on": True, "off": False, "adaptive": "adaptive"}
    _SESSION_FLAGS.setdefault(session_id, {})["thinking_mode"] = mapping[mode]
    labels = {"on": "已开启思考（固定 budget）", "off": "已关闭思考", "adaptive": "已设为自适应（模型自主决定）"}
    return CommandResult(success=True, output=f"✅ {labels[mode]}（本 session 有效）")


async def _cmd_config(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """查看或修改 session 配置"""
    from session_flags import get_all_session_flags, _SESSION_FLAGS, _FLAG_DEFAULTS, _parse_value

    session_id = context.get("session_id", "default")
    opt = (args or "").strip().split()

    # 无参数 → 列出所有配置
    if not opt:
        flags = get_all_session_flags(session_id)
        lines = ["**当前 session 配置**\n"]
        desc_map = {
            "compaction":     "对话历史自动压缩",
            "nudge":          "AI 回复后未完成需求提示",
            "verbose":        "详细模式",
            "max_turns":      "最大工具调用轮次",
            "budget_tokens":  "token 上限",
            "thinking_mode":  "推理模式（adaptive/on/off）",
            "thinking_budget":"推理 token 预算",
        }
        for k, v in flags.items():
            desc = desc_map.get(k, "")
            default_mark = " *(默认)*" if v == _FLAG_DEFAULTS.get(k) else ""
            lines.append(f"  `{k}` = **{v}**{default_mark}  {desc}")
        lines.append("\n用法：`/config <key> <value>`  例：`/config thinking_mode on`")
        return CommandResult(success=True, output="\n".join(lines))

    # 有参数 → 修改
    if len(opt) < 2:
        return CommandResult(success=False, output="用法：`/config <key> <value>`")
    key, value = opt[0], " ".join(opt[1:])
    if key not in _FLAG_DEFAULTS:
        valid = ", ".join(_FLAG_DEFAULTS.keys())
        return CommandResult(success=False, output=f"❌ 未知配置项：`{key}`\n可用：{valid}")
    try:
        parsed = _parse_value(key, value)
        _SESSION_FLAGS.setdefault(session_id, {})[key] = parsed
        return CommandResult(success=True, output=f"✅ `{key}` 已设置为 **{parsed}**")
    except Exception as e:
        return CommandResult(success=False, output=f"❌ 值无效：{e}")


async def _cmd_aicr_config(args: str, project_id: Optional[str], context: dict) -> CommandResult:
    """查看或切换 AICR 开关"""
    opt = (args or "").strip().lower()
    session_id = context.get("session_id", "")
    from session_flags import get_session_flag, _SESSION_FLAGS as _session_flags
    current_auto = _session_flags.get(session_id, {}).get("aicr_autoaicr", True)
    current_pre  = _session_flags.get(session_id, {}).get("aicr_precommit", False)

    if not opt:
        return CommandResult(success=True, output=(
            f"**AICR 当前状态**\n"
            f"- AutoAICR（写文件后自动审查）：{'开启 ✅' if current_auto else '关闭 ⭕'}\n"
            f"- PreCommit（提交前扫描）：{'开启 ✅' if current_pre else '关闭 ⭕'}\n\n"
            f"切换：`/aicr-config autoaicr` / `precommit` / `all` / `off`"
        ))
    if opt == "all":
        _session_flags.setdefault(session_id, {}).update({"aicr_autoaicr": True, "aicr_precommit": True})
        return CommandResult(success=True, output="AutoAICR + PreCommit 均已开启")
    elif opt == "off":
        _session_flags.setdefault(session_id, {}).update({"aicr_autoaicr": False, "aicr_precommit": False})
        return CommandResult(success=True, output="所有 AICR 审查已关闭")
    elif opt == "autoaicr":
        new_val = not current_auto
        _session_flags.setdefault(session_id, {})["aicr_autoaicr"] = new_val
        return CommandResult(success=True, output=f"AutoAICR 已{'开启' if new_val else '关闭'}")
    elif opt == "precommit":
        new_val = not current_pre
        _session_flags.setdefault(session_id, {})["aicr_precommit"] = new_val
        return CommandResult(success=True, output=f"PreCommit 已{'开启' if new_val else '关闭'}")
    return CommandResult(success=False, output=f"❌ 未知选项：{opt}。可选：autoaicr / precommit / all / off")
