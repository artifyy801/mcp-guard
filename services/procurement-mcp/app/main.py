import json
import os
import uuid
from contextlib import asynccontextmanager
from typing import Any

import asyncpg
from fastapi import FastAPI
from pydantic import BaseModel, Field, ValidationError

DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql://mcpguard:mcpguard_dev@localhost:5432/mcpguard"
)


class CreatePurchaseOrderInput(BaseModel):
    plant_id: str = Field(..., min_length=1, max_length=32, description="Plant scope ID, e.g. plant_pune")
    part_sku: str = Field(..., min_length=1, max_length=32, description="Spare part SKU to order")
    qty: int = Field(..., gt=0, le=10000, description="Order quantity (1 to 10,000)")
    idempotency_key: str = Field(..., min_length=4, max_length=64, description="Unique key to prevent duplicate POs")


class ApproveVendorPayoutInput(BaseModel):
    po_id: str = Field(..., min_length=1, max_length=40, description="Purchase order ID, e.g. PO-1001")
    plant_id: str = Field(..., min_length=1, max_length=32, description="Plant scope ID, e.g. plant_pune")
    vendor_name: str = Field(..., min_length=1, max_length=120, description="Vendor legal name")
    idempotency_key: str = Field(..., min_length=4, max_length=64, description="Unique key to prevent duplicate payouts")


TOOLS = [
    {
        "name": "create_purchase_order",
        "description": "Create an idempotent spare-part purchase order for a plant based on current catalog unit cost.",
        "inputSchema": CreatePurchaseOrderInput.model_json_schema(),
    },
    {
        "name": "approve_vendor_payout",
        "description": "Approve and initiate a vendor payout against an existing purchase order at a plant.",
        "inputSchema": ApproveVendorPayoutInput.model_json_schema(),
    },
]


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.pool = await asyncpg.create_pool(DATABASE_URL, min_size=2, max_size=10)
    try:
        yield
    finally:
        await app.state.pool.close()


app = FastAPI(title="procurement-mcp", version="1.0.0", lifespan=lifespan)


def jsonrpc_ok(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def jsonrpc_err(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def tool_text(payload: dict[str, Any], is_error: bool = False) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(payload, default=str)}],
        "isError": is_error,
    }


@app.get("/health")
async def health() -> dict[str, str]:
    async with app.state.pool.acquire() as conn:
        await conn.execute("SELECT 1")
    return {"status": "ok", "service": "procurement-mcp"}


@app.post("/mcp")
async def mcp_endpoint(body: dict[str, Any]) -> dict[str, Any]:
    req_id = body.get("id")
    method = body.get("method")
    params = body.get("params") or {}

    if method == "initialize":
        return jsonrpc_ok(
            req_id,
            {
                "protocolVersion": "2024-11-05",
                "serverInfo": {"name": "procurement-mcp", "version": "1.0.0"},
                "capabilities": {"tools": {}},
            },
        )

    if method == "tools/list":
        return jsonrpc_ok(req_id, {"tools": TOOLS})

    if method == "tools/call":
        tool_name = params.get("name")
        raw_args = params.get("arguments") or {}

        if tool_name == "create_purchase_order":
            try:
                args = CreatePurchaseOrderInput.model_validate(raw_args)
            except ValidationError as exc:
                return jsonrpc_ok(req_id, tool_text({"error": exc.errors()}, is_error=True))

            async with app.state.pool.acquire() as conn:
                existing = await conn.fetchrow(
                    "SELECT po_id, plant_id, part_sku, qty, total_cost_usd, status, created_at FROM purchase_orders WHERE idempotency_key = $1",
                    args.idempotency_key,
                )
                if existing:
                    return jsonrpc_ok(req_id, tool_text({**dict(existing), "idempotent_replay": True}))

                part = await conn.fetchrow(
                    "SELECT unit_cost_usd FROM parts_inventory WHERE part_sku = $1 AND plant_id = $2",
                    args.part_sku,
                    args.plant_id,
                )
                if not part:
                    return jsonrpc_ok(
                        req_id,
                        tool_text({"error": f"Part {args.part_sku} not registered at {args.plant_id}"}, is_error=True),
                    )

                po_id = f"PO-{uuid.uuid4().hex[:8].upper()}"
                total_cost = float(part["unit_cost_usd"]) * args.qty
                row = await conn.fetchrow(
                    """
                    INSERT INTO purchase_orders (po_id, plant_id, part_sku, qty, total_cost_usd, status, idempotency_key)
                    VALUES ($1, $2, $3, $4, $5, 'PENDING', $6)
                    RETURNING po_id, plant_id, part_sku, qty, total_cost_usd, status, created_at
                    """,
                    po_id,
                    args.plant_id,
                    args.part_sku,
                    args.qty,
                    total_cost,
                    args.idempotency_key,
                )
            return jsonrpc_ok(req_id, tool_text({**dict(row), "idempotent_replay": False}))

        if tool_name == "approve_vendor_payout":
            try:
                args = ApproveVendorPayoutInput.model_validate(raw_args)
            except ValidationError as exc:
                return jsonrpc_ok(req_id, tool_text({"error": exc.errors()}, is_error=True))

            async with app.state.pool.acquire() as conn:
                existing = await conn.fetchrow(
                    "SELECT payout_id, po_id, plant_id, vendor_name, amount_usd, status, created_at FROM vendor_payouts WHERE idempotency_key = $1",
                    args.idempotency_key,
                )
                if existing:
                    return jsonrpc_ok(req_id, tool_text({**dict(existing), "idempotent_replay": True}))

                po = await conn.fetchrow(
                    "SELECT po_id, total_cost_usd FROM purchase_orders WHERE po_id = $1 AND plant_id = $2",
                    args.po_id,
                    args.plant_id,
                )
                if not po:
                    return jsonrpc_ok(
                        req_id,
                        tool_text({"error": f"PO {args.po_id} not found in {args.plant_id}"}, is_error=True),
                    )

                payout_id = f"PAY-{uuid.uuid4().hex[:8].upper()}"
                async with conn.transaction():
                    await conn.execute(
                        "UPDATE purchase_orders SET status = 'APPROVED' WHERE po_id = $1 AND status = 'PENDING'",
                        args.po_id,
                    )
                    row = await conn.fetchrow(
                        """
                        INSERT INTO vendor_payouts (payout_id, po_id, plant_id, vendor_name, amount_usd, status, idempotency_key)
                        VALUES ($1, $2, $3, $4, $5, 'INITIATED', $6)
                        RETURNING payout_id, po_id, plant_id, vendor_name, amount_usd, status, created_at
                        """,
                        payout_id,
                        args.po_id,
                        args.plant_id,
                        args.vendor_name,
                        po["total_cost_usd"],
                        args.idempotency_key,
                    )
            return jsonrpc_ok(req_id, tool_text({**dict(row), "idempotent_replay": False}))

        return jsonrpc_err(req_id, -32601, f"Unknown tool: {tool_name}")

    return jsonrpc_err(req_id, -32601, f"Unsupported method: {method}")
