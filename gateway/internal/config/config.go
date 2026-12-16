package config

import (
	"os"

	"gopkg.in/yaml.v3"
)

type UpstreamConfig struct {
	URL string `yaml:"url"`
}

type RateLimitConfig struct {
	RequestsPerSecond float64 `yaml:"requests_per_second"`
	Burst             int     `yaml:"burst"`
}

type ToolPolicy struct {
	Upstream       string `yaml:"upstream"`
	RequiredScope  string `yaml:"required_scope"`
	TenantArgument string `yaml:"tenant_argument"`
}

type PolicyConfig struct {
	Upstreams map[string]UpstreamConfig `yaml:"upstreams"`
	RateLimit RateLimitConfig           `yaml:"rate_limit"`
	Tools     map[string]ToolPolicy     `yaml:"tools"`
}

func LoadPolicies(path string) (*PolicyConfig, error) {
	raw, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var cfg PolicyConfig
	if err := yaml.Unmarshal(raw, &cfg); err != nil {
		return nil, err
	}
	if cfg.RateLimit.RequestsPerSecond <= 0 {
		cfg.RateLimit.RequestsPerSecond = 10
	}
	if cfg.RateLimit.Burst <= 0 {
		cfg.RateLimit.Burst = 20
	}
	return &cfg, nil
}
