package ratelimit

import (
	"sync"

	"golang.org/x/time/rate"
)

type AgentLimiter struct {
	mu       sync.Mutex
	limiters map[string]*rate.Limiter
	rps      rate.Limit
	burst    int
}

func NewAgentLimiter(rps float64, burst int) *AgentLimiter {
	return &AgentLimiter{
		limiters: make(map[string]*rate.Limiter),
		rps:      rate.Limit(rps),
		burst:    burst,
	}
}

func (a *AgentLimiter) Allow(agentID string) bool {
	a.mu.Lock()
	lim, ok := a.limiters[agentID]
	if !ok {
		lim = rate.NewLimiter(a.rps, a.burst)
		a.limiters[agentID] = lim
	}
	a.mu.Unlock()
	return lim.Allow()
}
