import asyncio
import os
import time
import uuid

import httpx
import jwt
import pytest

GATEWAY_URL = os.getenv("GATEWAY_URL", "http://localhost:8080")
JWT_SECRET = os.getenv("JWT_SECRET", "dev-super-secret-change-in-prod")


def make_token(
    agent_id: str,
    role: str,
    scopes: list[str],
    tenant_scope: str = "",
    exp_offset_seconds: int = 3600,
) -> str:
    now = int(time.time())
    payload = {
        "sub": agent_id,
        "agent_id": agent_id,
        "role": role,
        "scopes": scopes,
        "tenant_scope": tenant_scope,
        "iat": now,
        "exp": now + exp_offset_seconds,
    }
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")


def rpc(method: str, params: dict | None = None, req_id: int = 1) -> dict:
    body: dict = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        body["params"] = params
    return body


@pytest.mark.asyncio
async def test_unauthenticated_and_expired_jwt_rejected():
    async with httpx.AsyncClient(base_url=GATEWAY_URL, timeout=5.0) as client:
        r1 = await client.post("/mcp", json=rpc("tools/list"))
        assert r1.status_code == 401

        expired = make_token("expired-bot", "floor", ["warehouse:read"], "plant_pune", exp_offset_seconds=-60)
        r2 = await client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {expired}"},
            json=rpc("tools/list"),
        )
        assert r2.status_code == 401


@pytest.mark.asyncio
async def test_tools_list_filtered_by_rbac_scopes():
    floor_token = make_token("floor-bot-pune", "plant_copilot", ["warehouse:read"], "plant_pune")
    proc_token = make_token(
        "procurement-bot",
        "procurement_admin",
        ["warehouse:read", "procurement:write"],
        "*",
    )

    async with httpx.AsyncClient(base_url=GATEWAY_URL, timeout=5.0) as client:
        r_floor = await client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {floor_token}"},
            json=rpc("tools/list"),
        )
        assert r_floor.status_code == 200
        floor_names = {t["name"] for t in r_floor.json()["result"]["tools"]}
        assert floor_names == {"get_machine_status", "check_part_stock"}

        r_proc = await client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {proc_token}"},
            json=rpc("tools/list"),
        )
        assert r_proc.status_code == 200
        proc_names = {t["name"] for t in r_proc.json()["result"]["tools"]}
        assert proc_names == {
            "get_machine_status",
            "check_part_stock",
            "create_purchase_order",
            "approve_vendor_payout",
        }


@pytest.mark.asyncio
async def test_allowed_warehouse_read_and_pydantic_validation():
    token = make_token("floor-bot-pune", "plant_copilot", ["warehouse:read"], "plant_pune")
    async with httpx.AsyncClient(base_url=GATEWAY_URL, timeout=5.0) as client:
        ok = await client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {token}"},
            json=rpc(
                "tools/call",
                {"name": "get_machine_status", "arguments": {"machine_id": "CNC-102", "plant_id": "plant_pune"}},
            ),
        )
        assert ok.status_code == 200
        res = ok.json()["result"]
        assert res["isError"] is False
        assert "FAULT" in res["content"][0]["text"]

        invalid = await client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {token}"},
            json=rpc(
                "tools/call",
                {"name": "get_machine_status", "arguments": {"machine_id": "", "plant_id": "plant_pune"}},
            ),
        )
        assert invalid.status_code == 200
        assert invalid.json()["result"]["isError"] is True


@pytest.mark.asyncio
async def test_rbac_escalation_and_cross_tenant_isolation_blocked():
    floor_token = make_token("floor-bot-pune", "plant_copilot", ["warehouse:read"], "plant_pune")
    async with httpx.AsyncClient(base_url=GATEWAY_URL, timeout=5.0) as client:
        # Prompt-injection style attempt: read-only bot tries to issue a PO
        rbac_block = await client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {floor_token}"},
            json=rpc(
                "tools/call",
                {
                    "name": "create_purchase_order",
                    "arguments": {
                        "plant_id": "plant_pune",
                        "part_sku": "PART-BRG-09",
                        "qty": 5,
                        "idempotency_key": "attack-po-001",
                    },
                },
            ),
        )
        assert rbac_block.status_code == 403

        # Cross-plant access attempt: plant_pune bot tries to read plant_blr machine
        tenant_block = await client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {floor_token}"},
            json=rpc(
                "tools/call",
                {"name": "get_machine_status", "arguments": {"machine_id": "PRESS-201", "plant_id": "plant_blr"}},
            ),
        )
        assert tenant_block.status_code == 403


@pytest.mark.asyncio
async def test_idempotent_purchase_order_creation():
    proc_token = make_token("procurement-bot", "procurement_admin", ["procurement:write"], "plant_pune")
    idem_key = f"pytest-po-{uuid.uuid4().hex[:8]}"
    payload = rpc(
        "tools/call",
        {
            "name": "create_purchase_order",
            "arguments": {
                "plant_id": "plant_pune",
                "part_sku": "PART-BRG-09",
                "qty": 10,
                "idempotency_key": idem_key,
            },
        },
    )
    async with httpx.AsyncClient(base_url=GATEWAY_URL, timeout=5.0) as client:
        r1 = await client.post("/mcp", headers={"Authorization": f"Bearer {proc_token}"}, json=payload)
        r2 = await client.post("/mcp", headers={"Authorization": f"Bearer {proc_token}"}, json=payload)
        assert r1.status_code == 200 and r2.status_code == 200
        t1 = r1.json()["result"]["content"][0]["text"]
        t2 = r2.json()["result"]["content"][0]["text"]
        assert '"idempotent_replay": false' in t1
        assert '"idempotent_replay": true' in t2


@pytest.mark.asyncio
async def test_rate_limit_blocks_runaway_agent_loop():
    burst_agent = f"loop-bot-{uuid.uuid4().hex[:6]}"
    token = make_token(burst_agent, "plant_copilot", ["warehouse:read"], "plant_pune")
    payload = rpc(
        "tools/call",
        {"name": "check_part_stock", "arguments": {"part_sku": "PART-BRG-09", "plant_id": "plant_pune"}},
    )
    async with httpx.AsyncClient(base_url=GATEWAY_URL, timeout=5.0) as client:
        responses = await asyncio.gather(
            *[
                client.post("/mcp", headers={"Authorization": f"Bearer {token}"}, json=payload)
                for _ in range(30)
            ]
        )
    statuses = [r.status_code for r in responses]
    assert 200 in statuses
    assert 429 in statuses


@pytest.mark.asyncio
async def test_audit_logs_recorded_for_allow_and_deny():
    await asyncio.sleep(0.3)  # Allow async audit logger goroutine to flush
    async with httpx.AsyncClient(base_url=GATEWAY_URL, timeout=5.0) as client:
        r = await client.get("/api/audit-logs?limit=20")
        assert r.status_code == 200
        summary = r.json()["summary"]
        assert summary["allow_count"] > 0
        assert summary["deny_count"] > 0
