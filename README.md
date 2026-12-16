# MCP-Guard: Policy-Enforced MCP Tool Gateway

A domain-agnostic **Golang** policy gateway (`MCP-Guard`) sitting in front of **async Python (FastAPI + Pydantic)** MCP microservices, backed by **PostgreSQL**, a **Next.js/TypeScript** audit trace viewer, **Kubernetes** manifests, and a **`pytest-asyncio`** security & latency evaluation harness.

Demo workload: **Factory & Supply-Chain ERP Ops** (`warehouse-mcp` for read-only machine/stock inspection; `procurement-mcp` for privileged, idempotent purchase orders and vendor payouts).

## Architecture

```text
AI Agent (Gemini / Claude / pytest)
        │  Bearer JWT (agent_id, role, scopes, tenant_scope)
        ▼
[ MCP-Guard Gateway (Go :8080) ] ──(async channel)──▶ PostgreSQL (audit_logs)
   ├── 1. JWT Signature & Expiry
   ├── 2. Per-Agent Token-Bucket Rate Limiter (429)
   ├── 3. Config-Driven RBAC Scope Filter (policies.yaml -> 403)
   ├── 4. Generalized Claim-to-Argument Tenant Check (403)
   └── 5. Parallel tools/list + tools/call Routing
        ├──▶ warehouse-mcp   (Python FastAPI :8001)
        └──▶ procurement-mcp (Python FastAPI :8002)

Next.js Trace Viewer (:3000) ──▶ GET /api/audit-logs
```

## Quickstart

1. **Start all services:**
   ```bash
   docker compose up --build -d
   ```
2. **Open the Trace Viewer:** `http://localhost:3000`
3. **Run the `pytest-asyncio` security & schema suite:**
   ```bash
   pip install -r evals/requirements.txt
   pytest -v evals/test_mcp_guard.py
   ```
4. **Run the latency overhead benchmark:**
   ```bash
   python evals/benchmark.py
   ```
5. *(Optional)* **Run the live Gemini agent demo:**
   ```bash
   export GEMINI_API_KEY="your-key"
   python evals/gemini_agent.py
   ```
