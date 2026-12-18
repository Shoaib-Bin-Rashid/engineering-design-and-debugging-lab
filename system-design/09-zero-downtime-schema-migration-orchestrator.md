# 09. Zero-Downtime Schema Migration Orchestrator

## 1. Problem Statement & Non-Functional Requirements

Design an automated PostgreSQL schema migration orchestrator for multi-terabyte production tables (100M–2B rows) that enforces expand-contract lifecycle safety, prevents lock-queue amplification outages, throttles backfills dynamically against live OLTP replication lag, and verifies parity before cutover.

### Concrete SLOs & Scale Targets
- **Table Scale:** Supports live migrations on tables up to 4 TB / 2B rows serving 20,000 OLTP writes/sec.
- **OLTP Latency Impact Budget:** Added p99 latency on foreground application queries <= +5 ms during backfill; zero `ACCESS EXCLUSIVE` lock held longer than 500 ms.
- **Replication Lag Ceiling:** Automatically pauses backfill chunks whenever synchronous/async replica lag exceeds 250 ms or primary CPU exceeds 70%.
- **Safety Gate Coverage:** 100% of DDL statements statically linted in CI and executed with `lock_timeout = '500ms'` and `statement_timeout = '5s'` (for DDL metadata locks).
- **Rollback Time Objective (RTO):** Instant (<= 5 seconds) traffic/read-path fallback during Expand & Dual-Write phases without data loss.

## 2. System Architecture

```mermaid
flowchart LR
    PR["Migration PR\n(SQL + Expand/Contract Spec)"] --> Linter["CI DDL Safety Linter\n(Lock & Compatibility Check)"]
    Linter -->|"Approved Plan"| Orch["Migration Orchestrator\n(State Machine Controller)"]
    Orch -->|"1. Short-Lock DDL\n(lock_timeout=500ms)"| PGPrimary[("PostgreSQL Primary")]
    Orch -->|"2. Throttled Keyset Backfill\n(1k-5k rows/chunk)"| PGPrimary
    PGPrimary -->|"WAL Stream"| PGReplica[("PostgreSQL Read Replicas")]
    Telemetry["DB Telemetry Sampler\n(Lag / CPU / Lock Waits)"] -->|"Feedback Loop (1s)"| Orch
    PGReplica -.-> Telemetry
    PGPrimary -.-> Telemetry
    Orch -->|"3. Checksum Parity Audit"| Verifier["Row Parity Verifier"]
```

## 3. Data Model & API Contract

### Orchestrator State Machine Schema

```sql
CREATE TABLE schema_migration_jobs (
    job_id              UUID PRIMARY KEY,
    table_name          TEXT NOT NULL,
    phase               TEXT NOT NULL CHECK (phase IN (
                            'EXPAND_DDL', 'DUAL_WRITE_ENABLED', 'BACKFILLING',
                            'VERIFYING', 'CUTOVER_COMPLETE', 'CONTRACT_READY', 'PAUSED', 'ABORTED'
                        )),
    cursor_last_pk      TEXT,
    rows_backfilled     BIGINT NOT NULL DEFAULT 0,
    batch_size          INT NOT NULL DEFAULT 2000,
    max_replica_lag_ms  INT NOT NULL DEFAULT 250,
    checksum_mismatches BIGINT NOT NULL DEFAULT 0,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

### Expand-Contract Lifecycle Spec (YAML/JSON)

```json
{
  "migration_id": "mig_2026_12_orders_currency_split",
  "target_table": "public.orders",
  "expand_ddl": [
    "ALTER TABLE public.orders ADD COLUMN amount_minor BIGINT;",
    "CREATE INDEX CONCURRENTLY idx_orders_amount_minor ON public.orders (tenant_id, amount_minor);"
  ],
  "backfill_sql": "UPDATE public.orders SET amount_minor = ROUND(amount_decimal * 100)::BIGINT WHERE order_id > $1 AND order_id <= $2 AND amount_minor IS NULL;",
  "verify_invariant": "SELECT COUNT(*) FROM public.orders WHERE amount_minor IS DISTINCT FROM ROUND(amount_decimal * 100)::BIGINT;",
  "contract_ddl": [
    "ALTER TABLE public.orders ADD CONSTRAINT chk_amount_minor_nn CHECK (amount_minor IS NOT NULL) NOT VALID;",
    "ALTER TABLE public.orders VALIDATE CONSTRAINT chk_amount_minor_nn;"
  ]
}
```

## 4. Core Engineering Trade-Offs

| Decision | Chosen Approach | Rejected Alternative | Engineering Rationale |
| :--- | :--- | :--- | :--- |
| Adding `NOT NULL` constraints | `ADD CONSTRAINT ... CHECK (col IS NOT NULL) NOT VALID` followed by `VALIDATE CONSTRAINT` (takes only `SHARE UPDATE EXCLUSIVE`) | `ALTER TABLE ... ALTER COLUMN SET NOT NULL` directly | Direct `SET NOT NULL` acquires `ACCESS EXCLUSIVE` for a full table scan, freezing all reads and writes for minutes on TB-scale tables; `NOT VALID` + `VALIDATE` lets live OLTP traffic continue uninterrupted. |
| Backfill pagination | Primary-key keyset pagination (`WHERE id > $cursor ORDER BY id LIMIT $batch`) with dynamic AIMD batch sizing | `OFFSET/LIMIT` or single mega-`UPDATE` transaction | Single `UPDATE` bloats MVCC dead tuples, exhausts WAL disk, and holds row locks across millions of rows; keyset batches keep WAL steady and let `autovacuum` reclaim dead tuples continuously. |
| Lock acquisition policy | Retry loop with `SET LOCAL lock_timeout = '500ms'` and jittered sleep (2 s–10 s) | Unbounded lock wait on `ALTER TABLE` | A queued `ACCESS EXCLUSIVE` request behind one long analytics query blocks ALL subsequent `SELECT`/`INSERT` queries behind it (lock-queue amplification); failing fast at 500 ms prevents cascading outages. |
| Column drop / rename | Mandatory two-release separation: drop column only after old app binaries are 100% drained (`CONTRACT_READY` + 48h soak) | Dropping or renaming columns in the same deploy as app code | Rolling deploys run N-1 and N versions simultaneously; dropping/renaming in-place breaks every N-1 pod immediately. |

## 5. Failure Modes & Mitigations

| Failure Mode | Detection Signal | Automated Mitigation | Recovery Procedure |
| :--- | :--- | :--- | :--- |
| Lock-queue amplification during DDL | `pg_stat_activity` shows `waiting` queries > 10 or `lock_timeout` error | `lock_timeout = '500ms'` immediately aborts DDL attempt, freeing queued OLTP queries; orchestrator backs off and retries off-peak | Identify blocking long-running query (`pg_blocking_pids`), cancel if analytical, retry DDL cleanly. |
| WAL surge / autovacuum dead-tuple bloat during backfill | Replica lag > 250 ms or `n_dead_tup / n_live_tup > 0.15` | AIMD controller halves `batch_size` (floor 100 rows) and inserts sleep pauses until lag < 100 ms and autovacuum catches up | Trigger manual `VACUUM (VERBOSE)` on target table if bloat persists; resume automatically from `cursor_last_pk`. |
| Dual-write bug leaves drift between old and new column | `Verifier` finds `checksum_mismatches > 0` | Orchestrator hard-blocks transition to `CUTOVER_COMPLETE` and emits sample diff PKs | Fix application dual-write bug, re-run targeted backfill over mismatched PK ranges, re-verify 0 mismatches. |
| `CREATE INDEX CONCURRENTLY` fails mid-build (e.g., unique violation) | Index marked `indisvalid = false` in `pg_index` | Orchestrator detects invalid index immediately and runs `DROP INDEX CONCURRENTLY` before retry | Clean invalid index metadata so planner and write path incur zero wasted index maintenance overhead. |

## 6. Security & Observability Invariants

- **Least-Privilege Migration Role:** Orchestrator authenticates via short-lived OIDC/Vault credentials scoped to schema migration privileges on explicitly whitelisted tables; cannot disable RLS or alter auth tables without break-glass approval.
- **Deterministic Idempotency:** Every job persists `cursor_last_pk` atomically; orchestrator crash/restart resumes without re-scanning completed ranges.
- **CI Static Guardrail Invariant:** Any migration PR containing raw `SET NOT NULL`, non-concurrent `CREATE INDEX`, `ADD COLUMN ... DEFAULT <volatile>`, or `DROP COLUMN` without an active contract ticket fails CI automatically.
- **Key Metrics & Alerts:** `migration_replica_lag_ms` (alert > 250 ms), `migration_lock_timeout_retries_total`, `migration_backfill_rows_per_sec`, `migration_parity_mismatch_count` (alert > 0).
