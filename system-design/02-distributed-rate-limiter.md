# 02. Distributed Rate Limiter

## 1. Problem Statement & Non-Functional Requirements

Design a multi-tenant, globally distributed API rate limiter enforced at edge gateways to protect downstream microservices from traffic spikes, credential stuffing, and noisy neighbors without becoming a latency bottleneck or single point of failure.

### Concrete SLOs & Scale Targets
- **Throughput:** 500,000 limit checks/sec globally across 12 PoPs; single regional cluster sustains 100,000 QPS.
- **Decision Latency:** p50 <= 1.2 ms, p95 <= 3.5 ms, p99 <= 8 ms added to the API request path.
- **Accuracy Target:** <= 1.5% over-admission error under burst traffic across distributed nodes; exact enforcement on single-region strict tiers (e.g., auth/login endpoints).
- **Availability:** 99.995% availability; must support configurable fail-open (public read APIs) and fail-closed (OTP/login/payment APIs) policies.
- **Config Propagation:** Rule updates propagate to all edge nodes within <= 5 seconds.

## 2. System Architecture

```mermaid
flowchart LR
    Client["API Client"] --> Edge["Edge Envoy / Gateway\nLocal Token Cache + Policy"]
    Edge -->|"Fast Path: Local Quota Batch"| Upstream["Origin API Service"]
    Edge -->|"Sync Lua Eval (Strict Tier)\nor Async Batch Flush"| Redis[("Regional Redis Cluster\nSharded by Tenant+Rule")]
    ControlPlane["Rate Limit Control Plane"] -->|"Versioned Snapshot Push"| ConfigStore[("etcd / S3 Config")]
    ConfigStore -->|"Watch / Poll <= 5s"| Edge
    Edge -->|"Decision Telemetry"| Metrics["Prometheus / OTel Pipeline"]
```

## 3. Data Model & API Contract

### Policy Rule Schema (JSON)

```json
{
  "rule_id": "rl_login_ip_v2",
  "tenant_id": "global",
  "algorithm": "sliding_window_counter",
  "scope_keys": ["client_ip", "route_template"],
  "limit": 20,
  "window_seconds": 60,
  "burst_allowance": 5,
  "sync_mode": "strict_atomic",
  "failure_policy": "fail_closed"
}
```

### Redis Atomic Key Layout & Lua Execution

- **Key Schema:** `rl:{tenant_id}:{rule_id}:{scope_hash}:{window_epoch}`
- **Atomic Sliding-Window Counter (Lua Script):**
  - Reads `current_window_count` and `previous_window_count` in a single Redis round-trip.
  - Computes weighted estimate: `effective = floor(prev * (1 - elapsed_ratio)) + curr`.
  - If `effective + cost <= limit`, increments current bucket with `EXPIRE = 2 * window_seconds` and returns `{allowed=1, remaining, reset_epoch}`.
  - Otherwise returns `{allowed=0, remaining=0, retry_after_ms}`.

### Internal gRPC Check Contract

- **RPC:** `RateLimitService.ShouldRateLimit(RateLimitRequest) returns (RateLimitResponse)`
- **HTTP Response Headers on Client Reply:**
  - `RateLimit-Limit: 20`
  - `RateLimit-Remaining: 14`
  - `RateLimit-Reset: 42`
  - On rejection: `429 Too Many Requests` + `Retry-After: 17`

## 4. Core Engineering Trade-Offs

| Decision | Chosen Approach | Rejected Alternative | Engineering Rationale |
| :--- | :--- | :--- | :--- |
| Rate limiting algorithm | Sliding Window Counter (two-bucket weighted interpolation) | Sliding Window Log (sorted set of every timestamp) | O(1) memory (two 64-bit counters per key) instead of O(N) per-request timestamps; eliminates fixed-window boundary double-burst spikes with <1% approximation error. |
| Consistency vs. latency | Tiered modes: `strict_atomic` (sync Redis Lua) for auth/billing; `local_batch` (local memory lease of `K` tokens flushed every 100 ms) for high-QPS APIs | Synchronous global consensus across PoPs | Global consensus adds 80-200 ms WAN RTT; regional Redis + local token leases keep p99 under 8 ms while capping cross-node drift. |
| Redis sharding | Hash-tag sharding by `{tenant_id:scope_hash}` | Single Redis primary | Avoids single-core CPU saturation at >120k ops/s and isolates hot keys to individual shards. |
| Clock synchronization | Redis server `TIME` inside Lua script (monotonic relative TTLs) | Gateway host wall-clock timestamps | Eliminates cross-host NTP skew bugs where different gateways compute conflicting window boundaries. |

## 5. Failure Modes & Mitigations

| Failure Mode | Detection Signal | Automated Mitigation | Recovery Procedure |
| :--- | :--- | :--- | :--- |
| Regional Redis shard timeout / failover | Redis RPC timeout > 5 ms or error rate > 1% | Circuit breaker opens within 500 ms; switches to local per-gateway fallback quota (`limit / active_gateways`) for fail-open routes or immediate `429/503` for fail-closed routes | Auto-close circuit via half-open probe when Redis p99 < 3 ms for 10 s; verify shard slot migration. |
| Hot-key attack (single IP/tenant > 80k QPS) | Single Redis shard CPU > 85% + gateway local rejection spike | Edge gateway caches `DENY` verdict locally until `reset_epoch` (negative caching), stopping repeated Redis hits | Promote abusive CIDR/token to L4/WAF drop rule; keep negative cache TTL bounded by window reset. |
| Bad policy rollout (e.g., `limit = 0`) | Synthetic canary 429 rate jumps > 5% on deploy | Control plane validates min-threshold invariants and runs 1% shadow-mode (`enforce=false`) before promoting version | Instant rollback to previous immutable config version hash in etcd/S3. |
| Memory exhaustion from high-cardinality spoofed keys | Redis `used_memory_ratio > 0.80` | Enforce mandatory `EXPIRE` on every key, cap key cardinality per rule via HyperLogLog alert, and use `volatile-ttl` eviction | Enable IP-prefix aggregation (`/24` IPv4, `/56` IPv6) on unauthenticated routes. |

## 6. Security & Observability Invariants

- **Header Spoofing Prevention:** Gateway derives `client_ip` strictly from the trusted rightmost proxy hop (`X-Forwarded-For` trimmed by known edge CIDR count), never trusting client-supplied headers.
- **No Unbounded Key Injection:** Scope keys are SHA-256 hashed before forming Redis keys, preventing Redis protocol injection or oversized key memory amplification.
- **Shadow Mode Verification:** Every new rule supports `mode: shadow` emitting `ratelimit_would_block_total` before enforcement so false positives are quantified before impact.
- **Key Metrics & Alerts:** `ratelimit_decision_latency_ms` (alert p99 > 8 ms), `ratelimit_fallback_active` (alert > 0 for 30 s), `ratelimit_blocked_total{rule_id,tenant_id}`, `redis_command_errors_total`.
