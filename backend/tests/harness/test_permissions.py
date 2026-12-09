"""
Harness Phase 3 自动化测试：异步权限审批

覆盖：
  T3-1  detect_risk 正确识别高风险操作
  T3-2  detect_risk 对低风险操作返回 None
  T3-3  gate.check 低风险直接放行（无挂起）
  T3-4  gate.check 高风险写库 + future 挂起 → resolve(True) 批准后恢复
  T3-5  gate.check 高风险 → resolve(False) 拒绝后抛 PermissionDeniedError
  T3-6  gate.check 超时自动拒绝（PermissionDeniedError）
  T3-7  已处理的请求再次 resolve 返回 False（幂等）
  T3-8  API 端点 /pending 和 /resolve 正确响应

"""
import asyncio
import pytest



# ─────────────────────────────────────────────────────────────────────────────
# Fixture：每个测试用独立的 PermissionGate（不共享 _pending 状态）
# ─────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def fresh_gate():
    from permissions.gate import PermissionGate
    return PermissionGate()


# ─────────────────────────────────────────────────────────────────────────────
# T3-1/T3-2  detect_risk 规则验证
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("tool,inp,expect_label_fragment", [
    ("shell",     {"command": "rm -rf /tmp"},            "删除文件"),
    ("shell",     {"command": "git push origin --force"},"强制推送"),
    ("shell",     {"command": "DROP TABLE users"},        "数据库"),
    ("shell",     {"command": "shutdown -h now"},         "关机"),
    ("shell",     {"command": "format C:"},               "格式化"),
    ("git_merge", {"target_branch": "main"},              "主干"),
    ("git_merge", {"target_branch": "master"},            "主干"),
])
def test_detect_risk_high_risk(tool, inp, expect_label_fragment):
    from permissions.gate import detect_risk
    label = detect_risk(tool, inp)
    assert label is not None, f"应检测为高风险: {tool} {inp}"
    assert expect_label_fragment in label, f"期望 label 包含 '{expect_label_fragment}', 实际: {label}"


@pytest.mark.parametrize("tool,inp", [
    ("shell",     {"command": "ls -la"}),
    ("shell",     {"command": "git log --oneline -10"}),
    ("shell",     {"command": "python -m pytest tests/"}),
    ("git_merge", {"target_branch": "feature/new-login"}),
    ("git_merge", {"target_branch": "develop"}),
    ("GlobAction",{}),
    ("GrepAction",{"pattern": "hello"}),
])
def test_detect_risk_low_risk(tool, inp):
    from permissions.gate import detect_risk
    assert detect_risk(tool, inp) is None, f"应为低风险: {tool} {inp}"


# ─────────────────────────────────────────────────────────────────────────────
# T3-3  低风险工具 gate.check 直接返回
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_gate_check_low_risk_passes(fresh_gate, monkeypatch, patched_db):
    # 低风险应立即返回，不挂起
    await asyncio.wait_for(
        fresh_gate.check("GlobAction", {"pattern": "*.py"}, {}),
        timeout=1.0,
    )
    # 没有抛异常，没有超时 → 通过


@pytest.mark.asyncio
@pytest.mark.parametrize("approved", [True, False], ids=["approve", "deny"])
async def test_gate_waits_for_decision(fresh_gate, monkeypatch, patched_db, approved):
    from permissions.gate import PermissionDeniedError

    notified = asyncio.Queue()

    async def notify(request_id, *_):
        notified.put_nowait(request_id)

    monkeypatch.setattr(fresh_gate, "_notify_frontend", notify)
    pending = asyncio.create_task(fresh_gate.check(
        "shell", {"command": "rm -rf /example"}, {"project_id": "__global__"},
    ))
    try:
        async with asyncio.timeout(3):
            request_id = await notified.get()
            before = await patched_db.fetch_one("SELECT status FROM permission_requests WHERE id=?", (request_id,))
            assert before["status"] == "pending"
            assert fresh_gate.resolve(request_id, approved)
            if approved:
                await pending
            else:
                with pytest.raises(PermissionDeniedError, match="被拒绝"):
                    await pending
            await fresh_gate.mark_resolved(request_id, approved)
        row = await patched_db.fetch_one("SELECT status FROM permission_requests WHERE id=?", (request_id,))
        assert row["status"] == ("approved" if approved else "denied")
    finally:
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)


@pytest.mark.asyncio
async def test_timeout_rejects_and_late_approval_is_ignored(fresh_gate, monkeypatch, patched_db):
    from permissions.gate import PermissionDeniedError

    monkeypatch.setattr("permissions.gate.APPROVAL_TIMEOUT_SECONDS", 0)
    with pytest.raises(PermissionDeniedError):
        await fresh_gate.check("shell", {"command": "rm -rf /example"}, {"project_id": "__global__"})
    row = await patched_db.fetch_one("SELECT id, status FROM permission_requests")
    assert row["status"] == "timeout"
    assert not fresh_gate.resolve(row["id"], True)
    assert not fresh_gate._pending


# ─────────────────────────────────────────────────────────────────────────────
# T3-8  API 端点测试（用 httpx.AsyncClient + FastAPI TestClient）
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_permissions_api_pending_empty(patched_db):
    from fastapi import FastAPI
    from api.permissions import router
    from httpx import AsyncClient, ASGITransport

    app = FastAPI()
    app.include_router(router)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/api/permissions/pending")
        assert resp.status_code == 200
        assert resp.json()["items"] == []


@pytest.mark.asyncio
async def test_permissions_api_resolve_not_found(patched_db):
    from fastapi import FastAPI
    from api.permissions import router
    from httpx import AsyncClient, ASGITransport

    app = FastAPI()
    app.include_router(router)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/permissions/nonexistent-id/resolve",
            json={"approved": True},
        )
        assert resp.status_code == 404


@pytest.mark.asyncio
async def test_immediate_response_to_notification_reaches_waiter(fresh_gate, patched_db, monkeypatch):
    from api import permissions
    monkeypatch.setattr(permissions, "db", patched_db)
    monkeypatch.setattr("permissions.gate.permission_gate", fresh_gate)
    monkeypatch.setattr("permissions.gate.detect_risk", lambda *_: "测试审批")
    monkeypatch.setattr("permissions.gate.APPROVAL_TIMEOUT_SECONDS", 0.05)

    async def notify(rid, *_):
        result = await permissions.resolve_permission(rid, permissions.ResolveRequest(approved=True))
        assert result["future_found"] is True

    monkeypatch.setattr(fresh_gate, "_notify_frontend", notify)
    await fresh_gate.check("example", {}, {})
    assert await patched_db.fetch_one("SELECT status FROM permission_requests") == {"status": "approved"}
    assert not fresh_gate._pending


@pytest.mark.asyncio
async def test_failed_persistence_does_not_wake_waiter(fresh_gate, patched_db, monkeypatch):
    import sqlite3
    from api import permissions
    monkeypatch.setattr(permissions, "db", patched_db)
    monkeypatch.setattr("permissions.gate.permission_gate", fresh_gate)
    await patched_db.insert("permission_requests", dict(id="sample", tool_name="example", risk_label="test", created_at="now"))
    future = asyncio.get_running_loop().create_future()
    fresh_gate._pending["sample"] = future
    await patched_db.execute("CREATE TRIGGER busy BEFORE UPDATE ON permission_requests BEGIN SELECT RAISE(ABORT,'busy'); END")
    with pytest.raises(sqlite3.IntegrityError, match="busy"):
        await permissions.resolve_permission("sample", permissions.ResolveRequest(approved=True))
    assert not future.done()
    assert await patched_db.fetch_one("SELECT status FROM permission_requests") == {"status": "pending"}


@pytest.mark.asyncio
async def test_only_first_approval_decision_is_accepted(fresh_gate, patched_db, monkeypatch):
    from api import permissions
    from fastapi import HTTPException
    monkeypatch.setattr(permissions, "db", patched_db)
    monkeypatch.setattr("permissions.gate.permission_gate", fresh_gate)
    await patched_db.insert("permission_requests", dict(id="sample", tool_name="example", risk_label="test", created_at="now"))
    results = await asyncio.gather(
        *(permissions.resolve_permission("sample", permissions.ResolveRequest(approved=v)) for v in (False, True)),
        return_exceptions=True)
    winner, = [r for r in results if isinstance(r, dict)]
    conflict, = [r for r in results if isinstance(r, HTTPException)]
    assert conflict.status_code == 409
    assert await patched_db.fetch_one("SELECT status FROM permission_requests") == {
        "status": "approved" if winner["approved"] else "denied"}
