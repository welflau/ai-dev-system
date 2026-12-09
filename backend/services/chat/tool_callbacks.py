"""聊天工具回调中的需求操作与项目卡片校验。"""
from typing import Any, Dict
from actions.host_operations import server_action


async def requirement_control(project_id, action_name, data):
    _ctx: Dict[str, Any] = {"project_id": project_id}
    if action_name == "pause_requirement":
        _ctx["requirement_id"] = data.get("requirement_id") or ""
        _ctx["reason"] = data.get("reason") or ""
    elif action_name == "pause_requirements_batch":
        _ctx["requirement_ids"] = data.get("requirement_ids") or []
        _ctx["filter"] = data.get("filter") or ""
        _ctx["reason"] = data.get("reason") or ""
    else:
        _ctx["requirement_id"] = data.get("requirement_id") or ""
    _res = await server_action(action_name).run(_ctx)
    if _res.success:
        return {"status": "ok", "result": _res.to_dict()}
    _err = _res.error or (_res.data or {}).get("message") or "操作失败"
    return {"status": "error", "message": _err}


async def project_card(data):
    # 项目 CLI 里打开本地目录 / 新建另一项目：走项目 SSE，勿只打全局暂存
    pdata = dict(data or {})
    traits = pdata.get("traits") or []
    if isinstance(traits, str):
        pdata["traits"] = [t.strip() for t in traits.replace("，", ",").split(",") if t.strip()]
    from project_draft import prepare
    _res = await prepare(pdata)
    if not _res.success:
        return {"status": "error", "message": _res.error or "确认卡片生成失败"}
    action_result = _res.data
    # switch_project 也推前端，由前端执行切换
    if action_result.get("type") not in ("confirm_project", "switch_project"):
        return {"status": "error", "message": "unexpected confirm_project result"}
    return {"action": action_result}
