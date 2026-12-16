"use client";

import { useCallback, useEffect, useState } from "react";

interface AuditLog {
  id: number;
  request_id: string;
  agent_id: string;
  agent_role: string;
  tenant_scope: string;
  tool_name: string;
  upstream_service: string;
  arguments: Record<string, unknown>;
  decision: "ALLOW" | "DENY";
  http_status: number;
  deny_reason: string;
  latency_ms: number;
  created_at: string;
}

interface Summary {
  allow_count: number;
  deny_count: number;
  total_count: number;
}

const GATEWAY_URL = process.env.NEXT_PUBLIC_GATEWAY_URL || "http://localhost:8080";

export default function TraceViewerPage() {
  const [decisionFilter, setDecisionFilter] = useState<string>("");
  const [summary, setSummary] = useState<Summary>({ allow_count: 0, deny_count: 0, total_count: 0 });
  const [logs, setLogs] = useState<AuditLog[]>([]);
  const [error, setError] = useState<string>("");

  const fetchLogs = useCallback(async () => {
    try {
      const qs = decisionFilter ? `?decision=${decisionFilter}&limit=50` : "?limit=50";
      const res = await fetch(`${GATEWAY_URL}/api/audit-logs${qs}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setSummary(data.summary);
      setLogs(data.logs || []);
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load audit logs");
    }
  }, [decisionFilter]);

  useEffect(() => {
    fetchLogs();
    const timer = setInterval(fetchLogs, 3000);
    return () => clearInterval(timer);
  }, [fetchLogs]);

  return (
    <main className="container">
      <h1 style={{ margin: 0, fontSize: 24 }}>MCP-Guard — Audit &amp; Policy Trace Viewer</h1>
      <p style={{ color: "#9ca3af", marginTop: 6, fontSize: 14 }}>
        Live governance stream across upstream MCP servers (auto-refreshes every 3s)
      </p>

      <div className="cards">
        <div className="card">
          <div className="card-label">Total Tool Calls</div>
          <div className="card-value">{summary.total_count}</div>
        </div>
        <div className="card">
          <div className="card-label">Allowed</div>
          <div className="card-value" style={{ color: "#6ee7b7" }}>{summary.allow_count}</div>
        </div>
        <div className="card">
          <div className="card-label">Blocked (RBAC / Scope / Rate)</div>
          <div className="card-value" style={{ color: "#fca5a5" }}>{summary.deny_count}</div>
        </div>
      </div>

      <div className="filters">
        {["", "ALLOW", "DENY"].map((opt) => (
          <button
            key={opt || "ALL"}
            className={decisionFilter === opt ? "active" : ""}
            onClick={() => setDecisionFilter(opt)}
          >
            {opt || "All Decisions"}
          </button>
        ))}
        <button onClick={fetchLogs} style={{ marginLeft: "auto" }}>Refresh</button>
      </div>

      {error && <p style={{ color: "#fca5a5" }}>Gateway error: {error}</p>}

      <table>
        <thead>
          <tr>
            <th>Time</th>
            <th>Agent (Role / Scope)</th>
            <th>Tool</th>
            <th>Arguments</th>
            <th>Decision</th>
            <th>Reason</th>
            <th>Latency</th>
          </tr>
        </thead>
        <tbody>
          {logs.map((row) => (
            <tr key={row.id}>
              <td>{new Date(row.created_at).toLocaleTimeString()}</td>
              <td>
                <div><strong>{row.agent_id}</strong></div>
                <div style={{ color: "#9ca3af", fontSize: 12 }}>
                  {row.agent_role} {row.tenant_scope ? `· ${row.tenant_scope}` : ""}
                </div>
              </td>
              <td>
                <code>{row.tool_name}</code>
                {row.upstream_service && (
                  <div style={{ color: "#9ca3af", fontSize: 11 }}>{row.upstream_service}</div>
                )}
              </td>
              <td><code>{JSON.stringify(row.arguments)}</code></td>
              <td>
                <span className={`badge ${row.decision === "ALLOW" ? "badge-allow" : "badge-deny"}`}>
                  {row.decision} ({row.http_status})
                </span>
              </td>
              <td style={{ color: "#fca5a5" }}>{row.deny_reason || "—"}</td>
              <td>{row.latency_ms.toFixed(2)} ms</td>
            </tr>
          ))}
          {logs.length === 0 && (
            <tr>
              <td colSpan={7} style={{ textAlign: "center", color: "#9ca3af", padding: 24 }}>
                No audit events yet. Run pytest or send requests through the gateway.
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </main>
  );
}
