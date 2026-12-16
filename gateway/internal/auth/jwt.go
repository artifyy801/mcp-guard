package auth

import (
	"errors"
	"slices"
	"strings"

	"github.com/golang-jwt/jwt/v5"
)

type AgentClaims struct {
	AgentID     string   `json:"agent_id"`
	Role        string   `json:"role"`
	Scopes      []string `json:"scopes"`
	TenantScope string   `json:"tenant_scope"`
	jwt.RegisteredClaims
}

func VerifyBearerToken(authHeader string, secret []byte) (*AgentClaims, error) {
	if authHeader == "" {
		return nil, errors.New("missing Authorization header")
	}
	parts := strings.SplitN(authHeader, " ", 2)
	if len(parts) != 2 || !strings.EqualFold(parts[0], "Bearer") {
		return nil, errors.New("invalid Authorization header format")
	}

	claims := &AgentClaims{}
	token, err := jwt.ParseWithClaims(parts[1], claims, func(t *jwt.Token) (any, error) {
		if _, ok := t.Method.(*jwt.SigningMethodHMAC); !ok {
			return nil, errors.New("unexpected signing method")
		}
		return secret, nil
	})
	if err != nil || !token.Valid {
		return nil, errors.New("invalid or expired token")
	}
	if claims.AgentID == "" {
		claims.AgentID = claims.Subject
	}
	if claims.AgentID == "" {
		return nil, errors.New("token missing agent_id")
	}
	return claims, nil
}

func HasScope(scopes []string, required string) bool {
	if required == "" {
		return true
	}
	return slices.Contains(scopes, required) || slices.Contains(scopes, "*")
}
