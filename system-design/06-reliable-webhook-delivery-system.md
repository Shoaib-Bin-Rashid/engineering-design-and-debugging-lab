# 06. Reliable Webhook Delivery System

## 1. Problem Statement & Non-Functional Requirements

Design a multi-tenant outbound webhook platform that delivers domain events (`invoice.paid`, `deployment.failed`, `alert.triggered`) to thousands of unreliable third-party HTTP endpoints with strict tenant isolation, cryptographic authenticity, exponential retry with DLQ, and SSRF immunity.

### Concrete SLOs & Scale Targets
- **Throughput:** 15,000 outbound webhook deliveries/sec sustained; 60,000 deliveries/sec burst during billing runs.
- **First-Attempt Dispatch Latency:** p50 <= 150 ms, p95 <= 800 ms, p99 <= 2,500 ms from event ingestion to initial HTTP POST.
- **Delivery Guarantee:** At-least-once delivery with deterministic `Webhook-Id` for consumer deduplication; 24-hour retry window across 10 exponential backoff attempts with jitter before dead-lettering.
- **Noisy-Neighbor Isolation:** A single dead or slow customer endpoint (10 s timeouts) must add <= 5 ms latency overhead to all other tenants.
- **Availability:** 99.95% ingestion acceptance availability; zero lost accepted events (durable WAL/DB commit prior to `202 Accepted`).

## 2. System Architecture

```mermaid
flowchart LR
    Producer["Internal Microservices"] -->|"Event + Idempotency Key"| IngestAPI["Webhook Ingest API"]
    IngestAPI --> EventDB[("PostgreSQL\nEvents + Subscriptions + Attempts")]
    IngestAPI --> ReadyQ["Tiered Delivery Queues\n(Fast / Retry / Slow-Tenant)"]
    ReadyQ --> Dispatcher["Stateless Dispatch Workers"]
    Dispatcher -->|"CONNECT via Egress Proxy"| EgressProxy["SSRF-Hardened Egress Proxy\n(DNS Pinning + Private CIDR Block)"]
    EgressProxy -->|"HTTPS POST + HMAC-SHA256"| Customer["Tenant Webhook Endpoint"]
    Dispatcher -->|"Outcome + Latency"| Circuit["Per-Endpoint Circuit Breaker\n(Redis State)"]
    Dispatcher -->|"Exhausted Retries"| DLQ["Dead-Letter Queue\n+ Replay API"]
```

## 3. Data Model & API Contract

### Core Tables

```sql
CREATE TABLE webhook_endpoints (
    endpoint_id     UUID PRIMARY KEY,
    tenant_id       UUID NOT NULL,
    target_url      TEXT NOT NULL,
    signing_secret  BYTEA NOT NULL,      -- Envelope-encrypted via KMS
    prev_secret     BYTEA,               -- Active during 24h dual-sign rotation
    secret_rotated  TIMESTAMPTZ,
    state           TEXT NOT NULL CHECK (state IN ('ACTIVE', 'PAUSED', 'CIRCUIT_OPEN')),
    max_concurrency SMALLINT NOT NULL DEFAULT 10
);

CREATE TABLE webhook_deliveries (
    delivery_id     UUID PRIMARY KEY,
    endpoint_id     UUID NOT NULL REFERENCES webhook_endpoints(endpoint_id),
    event_id        UUID NOT NULL,
    attempt_no      SMALLINT NOT NULL DEFAULT 0,
    next_attempt_at TIMESTAMPTZ NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('PENDING','DELIVERED','RETRYING','DEAD_LETTERED')),
    last_http_code  SMALLINT,
    last_error      TEXT,
    UNIQUE (endpoint_id, event_id)
);
```

### Outbound HTTP Request Contract

- **Method:** `POST <target_url>`
- **Headers:**
  - `Content-Type: application/json; charset=utf-8`
  - `Webhook-Id: msg_01J9Y...` (stable across all retries of the same delivery)
  - `Webhook-Timestamp: 1766041200` (Unix seconds, rejects replays > 300 s old)
  - `Webhook-Signature: v1=<hex_hmac_sha256(secret, "{id}.{ts}.{raw_body}")>` (comma-separated dual signatures during key rotation)
- **Timeout Policy:** 2 s TCP/TLS connect timeout, 8 s total response timeout, max 64 KiB response body read (discard rest), zero HTTP redirect following (`3xx` treated as delivery failure).

## 4. Core Engineering Trade-Offs

| Decision | Chosen Approach | Rejected Alternative | Engineering Rationale |
| :--- | :--- | :--- | :--- |
| Queue isolation for slow tenants | Dynamic demotion of slow/failing endpoints (`p95 > 2s` or error rate > 50%) into a dedicated `slow-lane` worker pool + per-endpoint concurrency semaphore | Single shared FIFO queue for all tenants | Prevents head-of-line blocking where one tenant timing out at 8 s starves all worker threads and delays healthy tenants' webhooks. |
| Retry scheduling | Exponential backoff (`15s, 45s, 2m, 5m, 15m, 30m, 1h, 2h, 6h, 12h`) with +/- 20% jitter via indexed time-bucket queue | Fixed 60-second retry loop | Avoids synchronized retry storms against recovering customer servers and minimizes wasted worker capacity during multi-hour outages. |
| Signing key rotation | Dual-signature header (`v1=new_sig,v1=old_sig`) active for a 24-hour overlap window | Atomic instant secret swap | Enables zero-downtime secret rotation without failing in-flight retries or forcing lockstep deploys on customer receivers. |
| HTTP redirects | Explicitly disabled (`follow_redirects = false`) | Automatic `301/302` following | Redirects are a primary SSRF bypass vector (public URL redirecting to `http://169.254.169.254/latest/meta-data/`) and leak `Webhook-Signature` headers to unintended hosts. |

## 5. Failure Modes & Mitigations

| Failure Mode | Detection Signal | Automated Mitigation | Recovery Procedure |
| :--- | :--- | :--- | :--- |
| Tenant endpoint goes down for 6 hours | 50 consecutive failures or >95% failure over 5 min | Trip per-endpoint circuit breaker (`CIRCUIT_OPEN`), park new events directly to delayed retry/DLQ, notify tenant owner via email | Half-open probe every 5 minutes (1 request); auto-close on `2xx`; tenant triggers bulk replay API (`POST /v1/endpoints/{id}/replay`). |
| DNS rebinding SSRF attack | Resolved IP changes between registration and delivery to private CIDR | Egress proxy resolves DNS at dial time, validates IP against deny-list (`10.0.0.0/8`, `127.0.0.0/8`, `169.254.0.0/16`, `172.16.0.0/12`, `192.168.0.0/16`, `fc00::/7`), and connects directly to that pinned IP | Reject delivery permanently as `SECURITY_BLOCKED` and alert security ops. |
| Tarpit endpoint (trickles 1 byte every 500 ms) | Worker socket duration hits hard 8 s deadline | Enforce total request deadline (not just idle read timeout) and cap response body read to 64 KiB | Demote endpoint to `slow-lane` pool and cap concurrency to 1. |
| Duplicate worker dispatch after lease expiry | Same `delivery_id` picked up by two workers | Receivers deduplicate using stable `Webhook-Id`; optimistic DB status update (`WHERE status='PENDING'`) narrows duplicate window | Document idempotent receiver verification pattern in customer SDKs. |

## 6. Security & Observability Invariants

- **Strict Egress Isolation:** Dispatch workers run in a dedicated VPC subnet with zero access to internal services or cloud instance metadata; all outbound traffic passes through the SSRF-enforcing egress proxy over HTTPS-only (TLS 1.2+ with valid public CA cert).
- **Constant-Time Signature Verification:** Reference SDKs verify `Webhook-Signature` using `hmac.compare_digest` and reject timestamps skewed by more than 5 minutes to prevent replay attacks.
- **No Payload Secrets in Logs:** Request bodies and signing secrets are never emitted to structured logs; only `delivery_id`, `endpoint_id`, HTTP status, DNS IP, and timing breakdown are logged.
- **Key Metrics & Alerts:** `webhook_dispatch_lag_ms` (alert p95 > 1000 ms), `webhook_slow_lane_depth`, `webhook_ssrf_blocks_total` (alert > 0), `webhook_dlq_entries_total`.
