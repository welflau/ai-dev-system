"""Run the connection form's temporary probe, restoring settings on every exit."""
from typing import Any, Dict


async def test_form(raw, settings, cloud_client, parsers):
    # 临时注入（ping 直接读 settings，且要求 ENABLED=true）
    saved: Dict[str, Any] = {}
    inject = parsers
    for payload_key, (attr, parser) in inject.items():
        if payload_key in raw and raw[payload_key] is not None:
            saved[attr] = getattr(settings, attr)
            try:
                setattr(settings, attr, parser(raw[payload_key]))
            except (TypeError, ValueError):
                pass
    # 测试连接无论表单里的「启用」开关状态如何都强制启用：
    # 目的是验卡，而不是验开关。原值已记入 saved，finally 会还原。
    if "MINIMAX_H3_ENABLED" not in saved:
        saved["MINIMAX_H3_ENABLED"] = getattr(settings, "MINIMAX_H3_ENABLED")
    setattr(settings, "MINIMAX_H3_ENABLED", True)

    try:
        probe = cloud_client.probe_provider("minimax_h3")
        if not probe["available"]:
            return {
                "status": "not_configured",
                "message": probe["hint"] or "卡密钥未配置或未启用",
                "probe": probe,
            }
        ok = await cloud_client.ping()
        return {
            "status": "ok" if ok else "error",
            "message": "卡密钥有效/已放行（鉴权通过）" if ok else "卡密钥无效或未加入白名单（HTTP 401/403）",
            "probe": probe,
        }
    except Exception as e:
        return {"status": "error", "message": str(e)[:200], "probe": None}
    finally:
        for attr, value in saved.items():
            setattr(settings, attr, value)
