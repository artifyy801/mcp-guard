FROM golang:1.25 AS builder

WORKDIR /src
COPY go.mod ./
COPY . .
RUN go mod tidy && CGO_ENABLED=0 GOOS=linux go build -o /out/mcp-guard-gateway ./cmd/server

FROM alpine:3.20
WORKDIR /app
COPY --from=builder /out/mcp-guard-gateway /app/mcp-guard-gateway
COPY policies.yaml /app/policies.yaml

EXPOSE 8080
CMD ["/app/mcp-guard-gateway"]
