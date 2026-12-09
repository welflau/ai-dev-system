"""Test the generation endpoint without a real model or prompt; task reads are separate evidence."""
import sqlite3
from urllib.parse import quote

import httpx

from config import settings


_PROBE = {
    "service_name": "connectivity_check", "api_name": "connectivity_check",
    "app_info": {"model": "check", "mode": ""},
    "task_query": {"path": {}, "params": {}, "json": {}, "data": {}, "file": {}}, "custom_data": {},
}


def _reply(response):
    try:
        obj = response.json()
    except ValueError:
        obj = None
    # Some gateway versions return HTTP 200 and put the rejection in JSON.
    code = response.status_code
    if code == 200 and isinstance(obj, dict):
        business = str(obj.get("code", ""))
        if business.isascii() and business.isdigit() and len(business) == 3 and int(business) >= 400:
            code = int(business)
    return code, obj


async def _can_read_task(client, base, headers, store, project_id):
    # Only use a recorded, completed task; a 200 for a made-up id isn't evidence.
    if store is None or base != settings.LIGHTAI_API_BASE.rstrip("/"):
        return False
    sql = """SELECT external_task_id FROM ai_gen_tasks
             WHERE provider='lightai' AND status='done' AND TRIM(external_task_id)<>''"""
    params = ()
    if project_id is not None:
        sql += " AND project_id=?"
        params = (project_id,)
    try:
        row = await store.fetch_one(sql + " ORDER BY created_at DESC LIMIT 1", params)
        if not row:
            return False
        path = "/api/lightai/get_task_status/" + quote(row["external_task_id"], safe="")
        res = await client.get(base + path, headers=headers)
        code, obj = _reply(res)
        if code != 200 or not isinstance(obj, dict) or str(obj.get("code", "")) not in ("", "0", "200"):
            return False
        data = obj.get("data")
        state = obj.get("status", data.get("status") if isinstance(data, dict) else None)
        return str(state) == "2"  # Recorded completed task, matching the provider's success state.
    except (httpx.HTTPError, sqlite3.Error):
        return False  # A failed optional read must not hide the generation endpoint's 429.


async def check(key=None, base=None, *, store=None, project_id=None):
    base = (base or settings.LIGHTAI_API_BASE).rstrip("/")
    if not key and base != settings.LIGHTAI_API_BASE.rstrip("/"):
        return {"status": "not_configured", "message": "测试新地址时，请同时填写该地址的 Key"}
    key = key or settings.LIGHTAI_API_KEY
    if not key:
        return {"status": "not_configured", "message": "尚未配置 Light AI 凭据"}
    headers = {"Authorization": "Bearer " + key}
    url = base + "/api/lightai/create_async_task"
    try:
        async with httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
            res = await client.post(url, headers=headers, json=_PROBE)
            code, obj = _reply(res)
            label = f"HTTP {code}" if code == res.status_code else f"服务代码 {code}"
            if code == 401:
                return {"status": "auth_rejected", "message": f"生成接口拒绝了当前凭据（{label}），请检查或更新 Key"}
            if code == 403:
                return {"status": "forbidden", "message": f"没有生成接口的访问权限（{label}），请核对账号权限"}
            if code == 429:
                readable = await _can_read_task(client, base, headers, store, project_id)
                prefix = "已有任务可查询；" if readable else ""
                retry = res.headers.get("Retry-After", "").strip()
                wait = f"请在 {retry} 秒后重试" if retry.isascii() and retry.isdigit() and len(retry) <= 6 else "请稍后重试"
                return {"status": "rate_limited", "task_readable": True if readable else None,
                        "message": f"{prefix}生成请求暂时受限（{label}），{wait}。这不表示 Key 失效。"}
            if code in (200, 400, 404, 422) and isinstance(obj, dict):
                # Some routes respond even without credentials; require an authentication challenge.
                control = await client.post(url, headers={"Authorization": "Bearer ads-intentionally-invalid-connectivity-check"}, json=_PROBE)
                if _reply(control)[0] in (401, 403):
                    return {"status": "ok", "message": "生成接口鉴权已通过"}
            return {"status": "unverified", "message": f"无法确认生成接口是否接受当前凭据（{label}），请稍后重试"}
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        return {"status": "unverified", "message": "无法验证 Light AI 连接，请检查服务地址、网络和证书"}
