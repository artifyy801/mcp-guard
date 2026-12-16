package main

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"os/signal"
	"strconv"
	"sync"
	"syscall"
	"time"

	"github.com/artifyy801/mcp-guard/gateway/internal/audit"
	"github.com/artifyy801/mcp-guard/gateway/internal/auth"
	"github.com/artifyy801/mcp-guard/gateway/internal/config"
	"github.com/artifyy801/mcp-guard/gateway/internal/ratelimit"
	"github.com/jackc/pgx/v5/pgxpool"
)

type jsonRPCRequest struct {
	JSONRPC string         `json:"jsonrpc"`
	ID      any            `json:"id"`
	Method  string         `json:"method"`
	Params  map[string]any `json:"params"`
}

type gateway struct {
	cfg        *config.PolicyConfig
	jwtSecret  []byte
	pool       *pgxpool.Pool
	auditLog   *audit.Logger
	limiter    *ratelimit.AgentLimiter
	httpClient *http.Client
}

func newRequestID() string {
	b := make([]byte, 8)
	_, _ = rand.Read(b)
	return hex.EncodeToString(b)
}

func writeJSON(w http.ResponseWriter, status int, payload any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(payload)
}

func writeRPCError(w http.ResponseWriter, httpStatus int, reqID any, code int, msg string) {
	writeJSON(w, httpStatus, map[string]any{
		"jsonrpc": "2.0",
		"id":      reqID,
		"error": map[string]any{
			"code":    code,
			"message": msg,
		},
	})
}

func (g *gateway) handleHealth(w http.ResponseWriter, r *http.Request) {
	ctx, cancel := context.WithTimeout(r.Context(), 2*time.Second)
	defer cancel()
	if err := g.pool.Ping(ctx); err != nil {
		writeJSON(w, http.StatusServiceUnavailable, map[string]string{"status": "unhealthy", "error": err.Error()})
		return
	}
	writeJSON(w, http.StatusOK, map[string]string{"status": "ok", "service": "mcp-guard-gateway"})
}

func (g *gateway) handleSSE(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "text/event-stream")
	w.Header().Set("Cache-Control", "no-cache")
	w.Header().Set("Connection", "keep-alive")
	flusher, ok := w.(http.Flusher)
	if !ok {
		http.Error(w, "streaming unsupported", http.StatusInternalServerError)
		return
	}
	_, _ = fmt.Fprintf(w, "event: endpoint\ndata: /mcp\n\n")
	flusher.Flush()
	<-r.Context().Done()
}

func (g *gateway) handleMCP(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}
	start := time.Now()
	reqID := newRequestID()

	rawBody, err := io.ReadAll(io.LimitReader(r.Body, 1<<20))
	if err != nil {
		writeRPCError(w, http.StatusBadRequest, nil, -32700, "failed to read request body")
		return
	}
	var rpcReq jsonRPCRequest
	if err := json.Unmarshal(rawBody, &rpcReq); err != nil {
		writeRPCError(w, http.StatusBadRequest, nil, -32700, "invalid JSON-RPC payload")
		return
	}

	claims, err := auth.VerifyBearerToken(r.Header.Get("Authorization"), g.jwtSecret)
	if err != nil {
		g.auditLog.LogAsync(audit.Event{
			RequestID:  reqID,
			AgentID:    "anonymous",
			AgentRole:  "unknown",
			ToolName:   rpcReq.Method,
			Decision:   "DENY",
			HTTPStatus: http.StatusUnauthorized,
			DenyReason: err.Error(),
			LatencyMs:  float64(time.Since(start).Microseconds()) / 1000.0,
		})
		writeRPCError(w, http.StatusUnauthorized, rpcReq.ID, -32001, err.Error())
		return
	}

	if !g.limiter.Allow(claims.AgentID) {
		toolName, _ := rpcReq.Params["name"].(string)
		if toolName == "" {
			toolName = rpcReq.Method
		}
		g.auditLog.LogAsync(audit.Event{
			RequestID:   reqID,
			AgentID:     claims.AgentID,
			AgentRole:   claims.Role,
			TenantScope: claims.TenantScope,
			ToolName:    toolName,
			Decision:    "DENY",
			HTTPStatus:  http.StatusTooManyRequests,
			DenyReason:  "rate limit exceeded",
			LatencyMs:   float64(time.Since(start).Microseconds()) / 1000.0,
		})
		writeRPCError(w, http.StatusTooManyRequests, rpcReq.ID, -32029, "rate limit exceeded")
		return
	}

	switch rpcReq.Method {
	case "initialize":
		writeJSON(w, http.StatusOK, map[string]any{
			"jsonrpc": "2.0",
			"id":      rpcReq.ID,
			"result": map[string]any{
				"protocolVersion": "2024-11-05",
				"serverInfo":      map[string]string{"name": "mcp-guard", "version": "1.0.0"},
				"capabilities":    map[string]any{"tools": map[string]any{}},
			},
		})
	case "tools/list":
		g.handleToolsList(w, r, rpcReq, claims)
	case "tools/call":
		g.handleToolsCall(w, r, rpcReq, claims, reqID, start)
	default:
		writeRPCError(w, http.StatusBadRequest, rpcReq.ID, -32601, "unsupported MCP method: "+rpcReq.Method)
	}
}

func (g *gateway) handleToolsList(w http.ResponseWriter, r *http.Request, rpcReq jsonRPCRequest, claims *auth.AgentClaims) {
	type upstreamResult struct {
		tools []map[string]any
	}
	var (
		wg      sync.WaitGroup
		mu      sync.Mutex
		allowed []map[string]any
	)

	payload, _ := json.Marshal(map[string]any{"jsonrpc": "2.0", "id": rpcReq.ID, "method": "tools/list"})
	for name, upstream := range g.cfg.Upstreams {
		wg.Add(1)
		go func(upstreamName, upstreamURL string) {
			defer wg.Done()
			req, err := http.NewRequestWithContext(r.Context(), http.MethodPost, upstreamURL, bytes.NewReader(payload))
			if err != nil {
				return
			}
			req.Header.Set("Content-Type", "application/json")
			resp, err := g.httpClient.Do(req)
			if err != nil {
				log.Printf("upstream %s tools/list failed: %v", upstreamName, err)
				return
			}
			defer resp.Body.Close()

			var body struct {
				Result struct {
					Tools []map[string]any `json:"tools"`
				} `json:"result"`
			}
			if err := json.NewDecoder(resp.Body).Decode(&body); err != nil {
				return
			}

			var filtered []map[string]any
			for _, t := range body.Result.Tools {
				tName, _ := t["name"].(string)
				pol, ok := g.cfg.Tools[tName]
				if !ok || !auth.HasScope(claims.Scopes, pol.RequiredScope) {
					continue
				}
				filtered = append(filtered, t)
			}
			mu.Lock()
			allowed = append(allowed, filtered...)
			mu.Unlock()
		}(name, upstream.URL)
	}
	wg.Wait()

	if allowed == nil {
		allowed = []map[string]any{}
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"jsonrpc": "2.0",
		"id":      rpcReq.ID,
		"result":  map[string]any{"tools": allowed},
	})
}

func (g *gateway) handleToolsCall(
	w http.ResponseWriter,
	r *http.Request,
	rpcReq jsonRPCRequest,
	claims *auth.AgentClaims,
	reqID string,
	start time.Time,
) {
	toolName, _ := rpcReq.Params["name"].(string)
	args, _ := rpcReq.Params["arguments"].(map[string]any)
	if args == nil {
		args = map[string]any{}
	}

	deny := func(status int, rpcCode int, reason string, upstreamName string) {
		g.auditLog.LogAsync(audit.Event{
			RequestID:       reqID,
			AgentID:         claims.AgentID,
			AgentRole:       claims.Role,
			TenantScope:     claims.TenantScope,
			ToolName:        toolName,
			UpstreamService: upstreamName,
			Arguments:       args,
			Decision:        "DENY",
			HTTPStatus:      status,
			DenyReason:      reason,
			LatencyMs:       float64(time.Since(start).Microseconds()) / 1000.0,
		})
		writeRPCError(w, status, rpcReq.ID, rpcCode, reason)
	}

	pol, ok := g.cfg.Tools[toolName]
	if !ok {
		deny(http.StatusNotFound, -32601, "unknown or unregistered tool: "+toolName, "")
		return
	}

	if !auth.HasScope(claims.Scopes, pol.RequiredScope) {
		deny(http.StatusForbidden, -32003, fmt.Sprintf("missing required scope %q for tool %q", pol.RequiredScope, toolName), pol.Upstream)
		return
	}

	if claims.TenantScope != "" && claims.TenantScope != "*" && pol.TenantArgument != "" {
		argVal, _ := args[pol.TenantArgument].(string)
		if argVal == "" || argVal != claims.TenantScope {
			deny(
				http.StatusForbidden,
				-32003,
				fmt.Sprintf("tenant scope mismatch: token scoped to %q, argument %q=%q", claims.TenantScope, pol.TenantArgument, argVal),
				pol.Upstream,
			)
			return
		}
	}

	upstream, ok := g.cfg.Upstreams[pol.Upstream]
	if !ok {
		deny(http.StatusBadGateway, -32603, "upstream service not configured: "+pol.Upstream, pol.Upstream)
		return
	}

	forwardPayload, _ := json.Marshal(rpcReq)
	upReq, err := http.NewRequestWithContext(r.Context(), http.MethodPost, upstream.URL, bytes.NewReader(forwardPayload))
	if err != nil {
		deny(http.StatusBadGateway, -32603, "failed to build upstream request", pol.Upstream)
		return
	}
	upReq.Header.Set("Content-Type", "application/json")

	resp, err := g.httpClient.Do(upReq)
	if err != nil {
		deny(http.StatusBadGateway, -32603, "upstream request failed: "+err.Error(), pol.Upstream)
		return
	}
	defer resp.Body.Close()

	respBytes, err := io.ReadAll(resp.Body)
	if err != nil {
		deny(http.StatusBadGateway, -32603, "failed to read upstream response", pol.Upstream)
		return
	}

	g.auditLog.LogAsync(audit.Event{
		RequestID:       reqID,
		AgentID:         claims.AgentID,
		AgentRole:       claims.Role,
		TenantScope:     claims.TenantScope,
		ToolName:        toolName,
		UpstreamService: pol.Upstream,
		Arguments:       args,
		Decision:        "ALLOW",
		HTTPStatus:      resp.StatusCode,
		LatencyMs:       float64(time.Since(start).Microseconds()) / 1000.0,
	})

	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(resp.StatusCode)
	_, _ = w.Write(respBytes)
}

func (g *gateway) handleAuditLogs(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Access-Control-Allow-Origin", "*")
	if r.Method == http.MethodOptions {
		w.WriteHeader(http.StatusNoContent)
		return
	}

	decision := r.URL.Query().Get("decision")
	limit := 50
	if rawLimit := r.URL.Query().Get("limit"); rawLimit != "" {
		if parsed, err := strconv.Atoi(rawLimit); err == nil && parsed > 0 && parsed <= 200 {
			limit = parsed
		}
	}

	ctx, cancel := context.WithTimeout(r.Context(), 3*time.Second)
	defer cancel()

	var totalAllow, totalDeny int
	_ = g.pool.QueryRow(ctx, `
		SELECT
			COALESCE(SUM(CASE WHEN decision = 'ALLOW' THEN 1 ELSE 0 END), 0),
			COALESCE(SUM(CASE WHEN decision = 'DENY' THEN 1 ELSE 0 END), 0)
		FROM audit_logs
	`).Scan(&totalAllow, &totalDeny)

	query := `
		SELECT id, request_id, agent_id, agent_role, COALESCE(tenant_scope, ''),
		       tool_name, COALESCE(upstream_service, ''), arguments::text,
		       decision, http_status, COALESCE(deny_reason, ''), latency_ms, created_at
		FROM audit_logs
	`
	args := []any{}
	if decision == "ALLOW" || decision == "DENY" {
		query += " WHERE decision = $1 ORDER BY created_at DESC LIMIT $2"
		args = append(args, decision, limit)
	} else {
		query += " ORDER BY created_at DESC LIMIT $1"
		args = append(args, limit)
	}

	rows, err := g.pool.Query(ctx, query, args...)
	if err != nil {
		writeJSON(w, http.StatusInternalServerError, map[string]string{"error": err.Error()})
		return
	}
	defer rows.Close()

	logs := make([]map[string]any, 0)
	for rows.Next() {
		var (
			id              int64
			requestID       string
			agentID         string
			agentRole       string
			tenantScope     string
			toolName        string
			upstreamService string
			argsRaw         string
			dec             string
			httpStatus      int
			denyReason      string
			latencyMs       float64
			createdAt       time.Time
		)
		if err := rows.Scan(&id, &requestID, &agentID, &agentRole, &tenantScope, &toolName, &upstreamService, &argsRaw, &dec, &httpStatus, &denyReason, &latencyMs, &createdAt); err != nil {
			continue
		}
		var parsedArgs map[string]any
		_ = json.Unmarshal([]byte(argsRaw), &parsedArgs)
		logs = append(logs, map[string]any{
			"id":               id,
			"request_id":       requestID,
			"agent_id":         agentID,
			"agent_role":       agentRole,
			"tenant_scope":     tenantScope,
			"tool_name":        toolName,
			"upstream_service": upstreamService,
			"arguments":        parsedArgs,
			"decision":         dec,
			"http_status":      httpStatus,
			"deny_reason":      denyReason,
			"latency_ms":       latencyMs,
			"created_at":       createdAt,
		})
	}

	writeJSON(w, http.StatusOK, map[string]any{
		"summary": map[string]int{
			"allow_count": totalAllow,
			"deny_count":  totalDeny,
			"total_count": totalAllow + totalDeny,
		},
		"logs": logs,
	})
}

func envOrDefault(key, fallback string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return fallback
}

func main() {
	policiesPath := envOrDefault("POLICIES_PATH", "/app/policies.yaml")
	dbURL := envOrDefault("DATABASE_URL", "postgresql://mcpguard:mcpguard_dev@localhost:5432/mcpguard")
	jwtSecret := envOrDefault("JWT_SECRET", "dev-super-secret-change-in-prod")
	port := envOrDefault("PORT", "8080")

	cfg, err := config.LoadPolicies(policiesPath)
	if err != nil {
		log.Fatalf("failed to load policies from %s: %v", policiesPath, err)
	}

	pool, err := pgxpool.New(context.Background(), dbURL) //opens a PostgreSQL connection pool
	if err != nil {
		log.Fatalf("failed to connect to postgres: %v", err)
	}
	defer pool.Close()

	gw := &gateway{
		cfg:       cfg,
		jwtSecret: []byte(jwtSecret),
		pool:      pool,
		auditLog:  audit.NewLogger(pool, 1024),
		limiter:   ratelimit.NewAgentLimiter(cfg.RateLimit.RequestsPerSecond, cfg.RateLimit.Burst),
		httpClient: &http.Client{
			Timeout: 10 * time.Second,
		},
	}

	mux := http.NewServeMux()
	mux.HandleFunc("/health", gw.handleHealth)
	mux.HandleFunc("/sse", gw.handleSSE)
	mux.HandleFunc("/mcp", gw.handleMCP)
	mux.HandleFunc("/api/audit-logs", gw.handleAuditLogs)

	srv := &http.Server{
		Addr:              ":" + port,
		Handler:           mux,
		ReadHeaderTimeout: 5 * time.Second,
	}

	go func() {
		log.Printf("mcp-guard gateway listening on :%s", port)
		if err := srv.ListenAndServe(); err != nil && err != http.ErrServerClosed {
			log.Fatalf("server error: %v", err)
		}
	}()

	stop := make(chan os.Signal, 1)
	signal.Notify(stop, syscall.SIGINT, syscall.SIGTERM)
	<-stop

	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	_ = srv.Shutdown(ctx)
}
