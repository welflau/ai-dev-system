"""执行已注册的斜杠命令，未注册时尝试项目技能。"""
import logging

from services.commands import CommandResult

logger = logging.getLogger("api.commands")


async def execute(name, args, project_id, context, *, handlers, match_project_skill, save_message):
    handler = handlers.get(name)
    if not handler:
        # 回退：若匹配到项目本地 Skill，返回 run_skill 指令，让前端转成聊天消息触发 AI 加载执行
        if project_id:
            try:
                skill_id = await match_project_skill(name, project_id)
                if skill_id:
                    return CommandResult(
                        success=True,
                        output=f"📚 通过 Skill `{name}` 执行…",
                        data={
                            "type": "run_skill",
                            "skill_id": skill_id,
                            "skill_name": name,
                            "args": args,
                        },
                    )
            except Exception as e:
                logger.debug("run_skill 回退匹配失败: %s", e)
        return CommandResult(success=False, output=f"未知命令：/{name}。输入 /help 查看可用命令。")

    try:
        result = await handler(args=args, project_id=project_id, context=context)
    except Exception as e:
        logger.error("命令 /%s 执行失败: %s", name, e, exc_info=True)
        result = CommandResult(success=False, output=f"命令执行失败: {e}")

    # 持久化「用户命令 + 命令输出」到 chat_messages（项目内 + 全局都存）
    # 失败仅 warning，不阻断命令返回
    try:
        eff_pid = project_id or "__global__"   # 与 chat.py 全局聊天约定一致
        eff_sid = (context or {}).get("session_id") or "default"
        await save_message(
            eff_pid, "user", f"/{name} {args}".strip(),
            session_id=eff_sid,
        )
        await save_message(
            eff_pid, "assistant", result.output or "",
            action={"type": "slash_command", "command": name, "success": result.success},
            session_id=eff_sid,
        )
    except Exception as _se:
        logger.warning("斜杠命令持久化失败: %s", _se)

    return result
