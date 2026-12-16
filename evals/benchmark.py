"""Measure p50/p95/p99 latency of direct warehouse-mcp vs. MCP-Guard gateway."""

import asyncio
import os
import statistics
import time

import httpx
import jwt

DIRECT_URL = os.getenv("DIRECT_URL", "http://localhost:8001/mcp")
GATEWAY_URL = os.getenv("GATEWAY_URL", "http://localhost:8080/mcp")
JWT_SECRET = os.getenv("JWT_SECRET", "dev-super-secret-change-in-prod")
TOTAL_REQUESTS = int(os.getenv("BENCH_REQUESTS", "200"))
CONCURRENCY = int(os.getenv("BENCH_CONCURRENCY", "10"))


def percentile(sorted_vals: list[float], pct: float) -> float:
    idx = int(len(sorted_vals) * pct)
    return sorted_vals[min(idx, len(sorted_vals) - 1)]


async def run_bench(url: str, tokens: list[str] | None = None) -> list[float]:
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "get_machine_status",
            "arguments": {"machine_id": "CNC-102", "plant_id": "plant_pune"},
        },
    }
    sem = asyncio.Semaphore(CONCURRENCY)
    latencies_ms: list[float] = []

    async with httpx.AsyncClient(timeout=10.0) as client:
        async def one_call(idx: int):
            headers = {"Authorization": f"Bearer {tokens[idx % len(tokens)]}"} if tokens else {}
            async with sem:
                t0 = time.perf_counter()
                r = await client.post(url, headers=headers, json=payload)
                r.raise_for_status()
                latencies_ms.append((time.perf_counter() - t0) * 1000.0)

        await asyncio.gather(*[one_call(i) for i in range(TOTAL_REQUESTS)])

    latencies_ms.sort()
    return latencies_ms


async def main():
    now = int(time.time())
    tokens = [
        jwt.encode(
            {
                "sub": f"bench-bot-{i}",
                "agent_id": f"bench-bot-{i}",
                "role": "bench",
                "scopes": ["warehouse:read"],
                "tenant_scope": "plant_pune",
                "iat": now,
                "exp": now + 3600,
            },
            JWT_SECRET,
            algorithm="HS256",
        )
        for i in range(20)
    ]

    direct = await run_bench(DIRECT_URL)
    gw = await run_bench(GATEWAY_URL, tokens)

    d_p50, d_p95, d_p99 = statistics.median(direct), percentile(direct, 0.95), percentile(direct, 0.99)
    g_p50, g_p95, g_p99 = statistics.median(gw), percentile(gw, 0.95), percentile(gw, 0.99)

    print(f"Requests: {TOTAL_REQUESTS} | Concurrency: {CONCURRENCY}")
    print(f"Direct warehouse-mcp : p50={d_p50:.2f}ms  p95={d_p95:.2f}ms  p99={d_p99:.2f}ms")
    print(f"Via MCP-Guard Gateway: p50={g_p50:.2f}ms  p95={g_p95:.2f}ms  p99={g_p99:.2f}ms")
    print(f"Gateway p95 overhead : {g_p95 - d_p95:+.2f}ms")


if __name__ == "__main__":
    asyncio.run(main())
