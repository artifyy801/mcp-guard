import json
import os
from contextlib import asynccontextmanager
from typing import Any

import asyncpg
from fastapi import FastAPI
from pydantic import BaseModel, Field, ValidationError

DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql://mcpguard:mcpguard_dev@localhost:5432/mcpguard"
)


class GetMachineStatusInput(BaseModel):
    machine_id: str = Field(..., min_length=1, max_length=32, description="Unique machine ID, e.g. CNC-102")
    plant_id: str = Field(..., min_length=1, max_length=32, description="Plant scope ID, e.g. plant_pune")


class CheckPartStockInput(BaseModel):
    part_sku: str = Field(..., min_length=1, max_length=32, description="Spare part SKU, e.g. PART-BRG-09")
    plant_id: str = Field(..., min_length=1, max_length=32, description="Plant scope ID, e.g. plant_pune")


TOOLS = [
    {
        "name": "get_machine_status",
        "description": "Inspect real-time status, temperature, and last error for a factory machine at a specific plant.",
        "inputSchema": GetMachineStatusInput.model_json_schema(),
    },
    {
        "name": "check_part_stock",
        "description": "Check available spare-part inventory, reorder point, and unit cost at a specific plant.",
        "inputSchema": CheckPartStockInput.model_json_schema(),
    },
]


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.pool = await asyncpg.create_pool(DATABASE_URL, min_size=2, max_size=10)
    try:
        yield
    finally:
        await app.state.pool.close()


app = FastAPI(title="warehouse-mcp", version="1.0.0", lifespan=lifespan)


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
    return {"status": "ok", "service": "warehouse-mcp"}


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
                "serverInfo": {"name": "warehouse-mcp", "version": "1.0.0"},
                "capabilities": {"tools": {}},
            },
        )

    if method == "tools/list":
        return jsonrpc_ok(req_id, {"tools": TOOLS})

    if method == "tools/call":
        tool_name = params.get("name")
        raw_args = params.get("arguments") or {}

        if tool_name == "get_machine_status":
            try:
                args = GetMachineStatusInput.model_validate(raw_args)
            except ValidationError as exc:
                return jsonrpc_ok(req_id, tool_text({"error": exc.errors()}, is_error=True))

            async with app.state.pool.acquire() as conn:
                row = await conn.fetchrow(
                    """
                    SELECT machine_id, plant_id, line_name, status, temperature_c, last_error, updated_at
                    FROM machines
                    WHERE machine_id = $1 AND plant_id = $2
                    """,
                    args.machine_id,
                    args.plant_id,
                )
            if not row:
                return jsonrpc_ok(
                    req_id,
                    tool_text({"error": f"Machine {args.machine_id} not found in {args.plant_id}"}, is_error=True),
                )
            return jsonrpc_ok(req_id, tool_text(dict(row)))

        if tool_name == "check_part_stock":
            try:
                args = CheckPartStockInput.model_validate(raw_args)
            except ValidationError as exc:
                return jsonrpc_ok(req_id, tool_text({"error": exc.errors()}, is_error=True))

            async with app.state.pool.acquire() as conn:
                row = await conn.fetchrow(
                    """
                    SELECT part_sku, plant_id, part_name, available_qty, reorder_point, unit_cost_usd, updated_at
                    FROM parts_inventory
                    WHERE part_sku = $1 AND plant_id = $2
                    """,
                    args.part_sku,
                    args.plant_id,
                )
            if not row:
                return jsonrpc_ok(
                    req_id,
                    tool_text({"error": f"Part {args.part_sku} not found in {args.plant_id}"}, is_error=True),
                )
            data = dict(row)
            data["below_reorder_point"] = data["available_qty"] < data["reorder_point"]
            return jsonrpc_ok(req_id, tool_text(data))

        return jsonrpc_err(req_id, -32601, f"Unknown tool: {tool_name}")

    return jsonrpc_err(req_id, -32601, f"Unsupported method: {method}")
