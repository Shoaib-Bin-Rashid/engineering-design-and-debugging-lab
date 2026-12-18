# 01. Idempotent Payment Ledger

## 1. Problem Statement & Non-Functional Requirements

Design a double-entry financial ledger backing multi-currency customer charges, refunds, and merchant payouts where network retries, client timeouts, and duplicate queue deliveries never result in double-debiting or unbalanced accounts.

### Concrete SLOs & Scale Targets
- **Throughput:** 2,500 write TPS sustained, 10,000 TPS peak (flash sales / payout batches); 15,000 balance read QPS.
- **Write Latency:** p50 <= 18 ms, p95 <= 45 ms, p99 <= 110 ms (single-region synchronous commit).
- **Read Latency (Balance Query):** p95 <= 10 ms via cached snapshots + delta tail; p99 <= 25 ms for strict serializable reads.
- **Availability:** 99.99% monthly uptime (<= 4.38 min downtime/month) for authorization and posting.
- **Durability & Consistency:** Zero lost committed transactions (RPO = 0, synchronous quorum commit across 3 AZs); RTO <= 60 seconds; strict double-entry invariant (`SUM(debits) == SUM(credits)` per transaction and currency).
- **Retention:** 7 years immutable online ledger storage; 10 years WORM cold archive for audit compliance.

## 2. System Architecture

```mermaid
flowchart LR
    Client["Payment API Client"] -->|"HTTPS + Idempotency-Key"| APIGW["API Gateway / AuthN"]
    APIGW --> LedgerSvc["Ledger Posting Service"]
    LedgerSvc -->|"1. Lock Key + Payload Hash"| PG[("PostgreSQL Primary\n3-AZ Sync Replication")]
    PG -->|"2. Atomic Double-Entry Commit"| PG
    PG -->|"Outbox Table CDC"| Relay["Transactional Outbox Relay"]
    Relay -->|"Exactly-Once Keyed Events"| Bus["Event Bus (Kafka)"]
    Bus --> Recon["Reconciliation Worker"]
    Bus --> ReadProj["Balance Projection Cache (Redis)"]
    LedgerSvc -.->|"Fast Non-Critical Reads"| ReadProj
    Recon -->|"Hourly Drift Audit"| PG
```

## 3. Data Model & API Contract

### Core Relational Schema (PostgreSQL)

```sql
CREATE TABLE accounts (
    account_id      UUID PRIMARY KEY,
    tenant_id       UUID NOT NULL,
    currency        CHAR(3) NOT NULL,
    normal_balance  TEXT NOT NULL CHECK (normal_balance IN ('DEBIT', 'CREDIT')),
    allow_negative  BOOLEAN NOT NULL DEFAULT FALSE,
    balance_minor   BIGINT NOT NULL DEFAULT 0,
    version         BIGINT NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE idempotency_keys (
    tenant_id       UUID NOT NULL,
    idem_key        TEXT NOT NULL,
    request_hash    BYTEA NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('IN_PROGRESS', 'COMPLETED', 'FAILED')),
    http_status     SMALLINT,
    response_body   JSONB,
    locked_until    TIMESTAMPTZ NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (tenant_id, idem_key)
);

CREATE TABLE journal_entries (
    entry_id        UUID PRIMARY KEY,
    tenant_id       UUID NOT NULL,
    idem_key        TEXT NOT NULL,
    currency        CHAR(3) NOT NULL,
    posted_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, idem_key)
);

CREATE TABLE journal_lines (
    line_id         BIGSERIAL PRIMARY KEY,
    entry_id        UUID NOT NULL REFERENCES journal_entries(entry_id),
    account_id      UUID NOT NULL REFERENCES accounts(account_id),
    direction       TEXT NOT NULL CHECK (direction IN ('DEBIT', 'CREDIT')),
    amount_minor    BIGINT NOT NULL CHECK (amount_minor > 0)
);
```

### API Contract

- **Endpoint:** `POST /v1/ledger/entries`
- **Required Headers:** `Authorization: Bearer <jwt>`, `Idempotency-Key: <uuid-v4-or-client-token>`
- **Request Payload:**
```json
{
  "currency": "USD",
  "reference": "order_987231",
  "lines": [
    {"account_id": "acct_buyer_01", "direction": "DEBIT", "amount_minor": 4999},
    {"account_id": "acct_merchant_42", "direction": "CREDIT", "amount_minor": 4849},
    {"account_id": "acct_platform_fee", "direction": "CREDIT", "amount_minor": 150}
  ]
}
```
- **Response Semantics:**
  - `201 Created`: Entry committed; response cached in `idempotency_keys.response_body`.
  - `200 OK` (with `Idempotency-Replayed: true`): Identical `idem_key` + matching SHA-256 `request_hash`; returns stored payload verbatim.
  - `409 Conflict`: Key exists with `IN_PROGRESS` (retry with backoff) or mismatched `request_hash` (client bug — reject permanently).
  - `422 Unprocessable Entity`: Unbalanced legs (`SUM(debit) != SUM(credit)`), mixed currencies, or insufficient funds on non-negative account.

## 4. Core Engineering Trade-Offs

| Decision | Chosen Approach | Rejected Alternative | Engineering Rationale |
| :--- | :--- | :--- | :--- |
| Money representation | `BIGINT` minor units (cents/satoshis) + ISO 4217 scale table | `DOUBLE PRECISION` or `NUMERIC` everywhere | Eliminates IEEE-754 rounding drift while keeping arithmetic fast and index footprint compact (8 bytes). |
| Concurrency control on hot accounts | Deterministic `SELECT ... FOR UPDATE` ordered by `account_id` + sharded sub-accounts for platform fee sink | Optimistic concurrency (`WHERE version = ?`) on single platform fee account | Ordered pessimistic locks prevent deadlocks; sharding hot merchant/fee accounts across `N=64` sub-ledgers removes write serialization bottlenecks. |
| Idempotency storage | Same PostgreSQL database and transaction as `journal_entries` | External Redis idempotency cache | Single-DB ACID commit guarantees atomicity between posting the entry and persisting the idempotent receipt; Redis failover would risk double-posting. |
| Event publication | Transactional outbox table polled/streamed via CDC | Dual-write to PostgreSQL and Kafka in app handler | Eliminates split-brain where money moves in Postgres but Kafka publish fails after crash. |

## 5. Failure Modes & Mitigations

| Failure Mode | Detection Signal | Automated Mitigation | Recovery Procedure |
| :--- | :--- | :--- | :--- |
| Client timeout after DB commit | Retry arrives with identical `Idempotency-Key` | Lookup `idempotency_keys`, verify `request_hash`, replay stored `201` response body | None required; caller converges deterministically. |
| Worker crash holding `IN_PROGRESS` key | `locked_until < NOW()` while `status = 'IN_PROGRESS'` | Lease expiry (15 s) allows next retry to safely reclaim key if no `journal_entries` row exists | Alert on elevated stale-lock reclaims (>0.1% of writes); inspect OOM/SIGKILL telemetry. |
| Deadlock across multi-account transfers | PostgreSQL `40P01` deadlock metric > 0 | Enforce canonical ascending `account_id` lock acquisition order before `FOR UPDATE` | Bounded jittered retry (max 3 attempts) for rare external lock contention; page if non-zero post-fix. |
| Hot sink account contention (`acct_platform_fee`) | Lock wait p99 > 40 ms on specific `account_id` | Hash-route credits across 64 sub-accounts (`acct_platform_fee#00..63`); roll up asynchronously | Add sub-account partitions dynamically without schema change; update balance reader aggregation. |
| Primary AZ outage | Health check failure + synchronous replica promotion alert | Automated Patroni/RDS Multi-AZ failover to synchronous standby (`synchronous_commit = on`) | Verify zero uncommitted gap, drain connection pools, validate reconciliation checksums. |

## 6. Security & Observability Invariants

- **Immutability Invariant:** Database role used by `LedgerSvc` holds `INSERT`/`SELECT` on `journal_entries` and `journal_lines`, with `UPDATE`/`DELETE` revoked. Corrections occur strictly via compensating reversal entries.
- **Tenant Isolation:** Composite primary keys `(tenant_id, idem_key)` and Row-Level Security (RLS) enforce that one tenant cannot probe or collide with another tenant's idempotency keys or accounts.
- **Zero-Drift Reconciliation Invariant:** Hourly invariant checker verifies:
  1. `SUM(CASE WHEN direction='DEBIT' THEN amount_minor ELSE -amount_minor END) = 0` per `entry_id`.
  2. Every `accounts.balance_minor` equals the exact sum of its `journal_lines`. Any non-zero delta triggers a PagerDuty Sev-1 halt on automated payouts.
- **Key Metrics & Alerts:** `ledger_commit_latency_ms` (alert p99 > 150 ms for 5 min), `ledger_idempotency_conflict_total` (alert hash-mismatch spikes), `ledger_outbox_lag_seconds` (alert > 5 s), `ledger_reconciliation_drift_minor` (alert != 0 immediately).
