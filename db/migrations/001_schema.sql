-- 001_schema.sql
-- Factory & Supply-Chain ERP domain tables + Generalized Gateway Audit Log

CREATE TABLE IF NOT EXISTS machines (
    machine_id      VARCHAR(32) PRIMARY KEY,
    plant_id        VARCHAR(32) NOT NULL,
    line_name       VARCHAR(64) NOT NULL,
    status          VARCHAR(24) NOT NULL CHECK (status IN ('RUNNING', 'IDLE', 'MAINTENANCE', 'FAULT')),
    temperature_c   NUMERIC(5, 2) NOT NULL,
    last_error      TEXT,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_machines_plant_id ON machines (plant_id);

CREATE TABLE IF NOT EXISTS parts_inventory (
    part_sku        VARCHAR(32) NOT NULL,
    plant_id        VARCHAR(32) NOT NULL,
    part_name       VARCHAR(120) NOT NULL,
    available_qty   INT NOT NULL CHECK (available_qty >= 0),
    reorder_point   INT NOT NULL CHECK (reorder_point >= 0),
    unit_cost_usd   NUMERIC(10, 2) NOT NULL CHECK (unit_cost_usd >= 0),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (part_sku, plant_id)
);

CREATE TABLE IF NOT EXISTS purchase_orders (
    po_id           VARCHAR(40) PRIMARY KEY,
    plant_id        VARCHAR(32) NOT NULL,
    part_sku        VARCHAR(32) NOT NULL,
    qty             INT NOT NULL CHECK (qty > 0),
    total_cost_usd  NUMERIC(12, 2) NOT NULL CHECK (total_cost_usd >= 0),
    status          VARCHAR(24) NOT NULL CHECK (status IN ('PENDING', 'APPROVED', 'FULFILLED')),
    idempotency_key VARCHAR(64) NOT NULL UNIQUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_purchase_orders_plant_id ON purchase_orders (plant_id);

CREATE TABLE IF NOT EXISTS vendor_payouts (
    payout_id       VARCHAR(40) PRIMARY KEY,
    po_id           VARCHAR(40) NOT NULL REFERENCES purchase_orders (po_id),
    plant_id        VARCHAR(32) NOT NULL,
    vendor_name     VARCHAR(120) NOT NULL,
    amount_usd      NUMERIC(12, 2) NOT NULL CHECK (amount_usd > 0),
    status          VARCHAR(24) NOT NULL CHECK (status IN ('INITIATED', 'SETTLED')),
    idempotency_key VARCHAR(64) NOT NULL UNIQUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_vendor_payouts_plant_id ON vendor_payouts (plant_id);

-- Generalized append-only audit trail written by the Golang MCP-Guard gateway
CREATE TABLE IF NOT EXISTS audit_logs (
    id                  BIGSERIAL PRIMARY KEY,
    request_id          VARCHAR(64) NOT NULL,
    agent_id            VARCHAR(64) NOT NULL,
    agent_role          VARCHAR(32) NOT NULL,
    tenant_scope        VARCHAR(32),
    tool_name           VARCHAR(64) NOT NULL,
    upstream_service    VARCHAR(64),
    arguments           JSONB NOT NULL DEFAULT '{}'::jsonb,
    decision            VARCHAR(16) NOT NULL CHECK (decision IN ('ALLOW', 'DENY')),
    http_status         INT NOT NULL,
    deny_reason         TEXT,
    latency_ms          DOUBLE PRECISION NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_audit_logs_created_at ON audit_logs (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_logs_decision_created_at ON audit_logs (decision, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_logs_agent_created_at ON audit_logs (agent_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_logs_tool_name ON audit_logs (tool_name);
