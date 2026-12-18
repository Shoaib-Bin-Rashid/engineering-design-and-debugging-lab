# 07. Multi-Tenant RBAC Authorization Service

## 1. Problem Statement & Non-Functional Requirements

Design a centralized, low-latency, multi-tenant Role-Based Access Control (RBAC) and scoped permission engine serving microservices across an enterprise B2B SaaS platform, guaranteeing strict tenant isolation, sub-10 ms decision latency, and near-instant revocation.

### Concrete SLOs & Scale Targets
- **Throughput:** 120,000 `CheckPermission` RPCs/sec sustained; 350,000 RPCs/sec peak.
- **Decision Latency:** p50 <= 1.5 ms, p95 <= 4.5 ms, p99 <= 10 ms over internal mTLS gRPC.
- **Policy Revocation Freshness (Consistency):** Role removal or tenant suspension takes effect globally across all PDP nodes within <= 2 seconds (hard SLA <= 5 seconds).
- **Scale Dimensions:** 50,000 tenants, 5M users, 200M role bindings, 500 distinct resource actions.
- **Availability:** 99.995% availability; strict **fail-closed** (`DENY`) posture when policy state is unavailable or stale beyond max TTL.

## 2. System Architecture

```mermaid
flowchart LR
    Service["Calling Microservice\n(PEP Middleware)"] -->|"mTLS gRPC Check()"| PDP["Stateless PDP Cluster\n(In-Memory Tenant Policy Cache)"]
    AdminAPI["Policy Admin API"] -->|"Transactional Write\n+ Version Bump"| PG[("PostgreSQL Primary\nRLS-Protected Policy Store")]
    PG -->|"Logical Replication / Outbox"| Invalidator["Change Stream Publisher\n(NATS JetStream / Kafka)"]
    Invalidator -->|"Broadcast Tenant Version\n<= 500ms"| PDP
    PDP -->|"Cache Miss Hydrate"| ReadReplica[("PostgreSQL Read Replicas")]
    PDP -->|"Async Decision Stream"| AuditLog["Immutable Audit Pipeline"]
```

## 3. Data Model & API Contract

### Policy Schema (PostgreSQL)

```sql
CREATE TABLE tenant_policy_versions (
    tenant_id       UUID PRIMARY KEY,
    policy_version  BIGINT NOT NULL DEFAULT 1,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE roles (
    role_id         UUID PRIMARY KEY,
    tenant_id       UUID NOT NULL,
    name            TEXT NOT NULL,
    permissions     TEXT[] NOT NULL,     -- e.g. {'billing:invoice:read', 'project:member:invite'}
    UNIQUE (tenant_id, name)
);

CREATE TABLE role_bindings (
    binding_id      UUID PRIMARY KEY,
    tenant_id       UUID NOT NULL,
    principal_id    UUID NOT NULL,       -- user_id or service_account_id
    role_id         UUID NOT NULL REFERENCES roles(role_id),
    scope_type      TEXT NOT NULL CHECK (scope_type IN ('TENANT', 'WORKSPACE', 'PROJECT')),
    scope_id        UUID NOT NULL,
    expires_at      TIMESTAMPTZ
);
CREATE INDEX idx_bindings_lookup ON role_bindings (tenant_id, principal_id, scope_id);
```

### gRPC Evaluation Contract

- **RPC:** `AuthzService.Check(CheckRequest) returns (CheckResponse)`
- **Request:**
```json
{
  "tenant_id": "tnt_01H8...",
  "principal_id": "usr_01H9...",
  "action": "project:secret:rotate",
  "resource": {"scope_type": "PROJECT", "scope_id": "prj_8821", "parent_workspace_id": "wks_104"},
  "min_policy_version": 482
}
```
- **Response:**
```json
{
  "decision": "ALLOW",
  "evaluated_version": 483,
  "matched_binding_id": "bnd_9912",
  "reason_code": "ROLE_GRANT_EXPLICIT"
}
```
- **Evaluation Semantics:** Default `DENY`; explicit `DENY` overrides any `ALLOW`; hierarchical scope inheritance (`TENANT` -> `WORKSPACE` -> `PROJECT`) evaluated inside one deterministic lookup; expired bindings (`expires_at <= NOW()`) ignored.

## 4. Core Engineering Trade-Offs

| Decision | Chosen Approach | Rejected Alternative | Engineering Rationale |
| :--- | :--- | :--- | :--- |
| Permission storage vs. JWT claims | Centralized PDP with in-memory tenant-versioned cache + JWT carries only `sub`, `tenant_id`, and `token_id` | Embedding full role/permission lists inside 1-hour JWT access tokens | JWTs cannot be revoked immediately upon role downgrade and bloat HTTP headers past 8 KiB when users belong to dozens of workspaces. |
| Consistency on critical writes | Read-your-writes token (`min_policy_version` / ZedToken) returned by Admin API and passed on subsequent `Check` calls | Pure eventual consistency everywhere | Guarantees that immediately after an admin grants/revokes access, the admin UI and sensitive APIs never observe stale permissions without forcing every read to hit the primary DB. |
| Evaluation engine | Bounded, non-recursive role-to-permission table with fixed 3-level scope hierarchy (`TENANT` -> `WORKSPACE` -> `PROJECT`) | Arbitrary Turing-complete Rego/JS scripts per tenant | Eliminates infinite recursion, ReDoS, and unpredictable CPU tail latency; keeps evaluation O(bindings_for_principal) in microseconds. |
| Cache invalidation | Push-based `tenant_id -> policy_version` stream over NATS + 30 s hard TTL fallback | Polling DB every second per PDP | Push invalidation achieves < 500 ms propagation with minimal DB load; 30 s hard TTL bounds staleness even if a pub/sub message drops. |

## 5. Failure Modes & Mitigations

| Failure Mode | Detection Signal | Automated Mitigation | Recovery Procedure |
| :--- | :--- | :--- | :--- |
| Pub/Sub invalidation stream outage | PDP heartbeat gap > 3 s from invalidator | PDP degrades safely: honors cached entries only up to 5 s grace window for standard routes, bypasses cache to read replica for high-privilege actions, and fails closed if replica is unreachable | Restore NATS cluster, trigger full `tenant_policy_versions` watermark sync across all PDPs. |
| Cross-tenant confused deputy bug in caller | `principal_id` not active member of requested `tenant_id` | PDP strictly keys every query by `(tenant_id, principal_id)` and rejects mismatched JWT `tenant_id` claim before role evaluation | Emit Sev-1 `authz_cross_tenant_attempt_total` security alert with caller service identity. |
| Cache stampede after large enterprise tenant updates 10k bindings | Simultaneous cache misses for `tenant_id` > 500 QPS | Singleflight request coalescing per `(tenant_id, principal_id)` + asynchronous background refresh of hot tenant snapshots | Shed non-essential admin analytics queries on read replicas while PDP traffic stays prioritized. |
| Privilege escalation via role edit | Role mutation adds wildcard `*:*` or admin scope | Admin API enforces "cannot grant permission you do not hold" (subset invariant) + dual-approval for tenant-owner role edits | Audit log captures before/after role diff; automated rollback script reverts unauthorized version. |

## 6. Security & Observability Invariants

- **Default-Deny & Fail-Closed Invariant:** Any parsing error, missing tenant context, expired binding, unknown action string, or backend timeout returns `DENY` (never implicit `ALLOW`).
- **Database-Level Defense-in-Depth:** PostgreSQL tables enforce Row-Level Security (`tenant_id = current_setting('app.tenant_id')::uuid`) so even a SQL query bug in the service layer cannot read another tenant's bindings.
- **No Unbounded Wildcards:** Permission strings are validated against a compiled static catalog at write time (`^[a-z]+:[a-z_]+:[a-z_]+$`).
- **Key Metrics & Alerts:** `authz_check_latency_ms` (alert p99 > 10 ms), `authz_invalidation_lag_ms` (alert > 2000 ms), `authz_fail_closed_total` (alert > 0), `authz_cross_tenant_attempt_total` (alert > 0 immediately).
