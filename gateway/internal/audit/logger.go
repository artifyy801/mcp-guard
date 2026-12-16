package audit

import (
	"context"
	"encoding/json"
	"log"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

type Event struct {
	RequestID       string
	AgentID         string
	AgentRole       string
	TenantScope     string
	ToolName        string
	UpstreamService string
	Arguments       map[string]any
	Decision        string // "ALLOW" or "DENY"
	HTTPStatus      int
	DenyReason      string
	LatencyMs       float64
}

type Logger struct {
	pool *pgxpool.Pool
	ch   chan Event
}

func NewLogger(pool *pgxpool.Pool, bufferSize int) *Logger {
	l := &Logger{
		pool: pool,
		ch:   make(chan Event, bufferSize),
	}
	go l.worker()
	return l
}

func (l *Logger) LogAsync(ev Event) {
	select {
	case l.ch <- ev:
	default:
		log.Printf("audit buffer full, dropping event request_id=%s tool=%s", ev.RequestID, ev.ToolName)
	}
}

func (l *Logger) worker() {
	for ev := range l.ch {
		argsJSON, err := json.Marshal(ev.Arguments)
		if err != nil || ev.Arguments == nil {
			argsJSON = []byte("{}")
		}
		ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		_, err = l.pool.Exec(
			ctx,
			`INSERT INTO audit_logs (
				request_id, agent_id, agent_role, tenant_scope,
				tool_name, upstream_service, arguments, decision,
				http_status, deny_reason, latency_ms
			) VALUES ($1,$2,$3,NULLIF($4,''),$5,NULLIF($6,''),$7::jsonb,$8,$9,NULLIF($10,''),$11)`,
			ev.RequestID, ev.AgentID, ev.AgentRole, ev.TenantScope,
			ev.ToolName, ev.UpstreamService, string(argsJSON), ev.Decision,
			ev.HTTPStatus, ev.DenyReason, ev.LatencyMs,
		)
		cancel()
		if err != nil {
			log.Printf("failed to write audit log: %v", err)
		}
	}
}
