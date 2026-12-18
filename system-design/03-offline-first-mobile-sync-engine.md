# 03. Offline-First Mobile Sync Engine

## 1. Problem Statement & Non-Functional Requirements

Design a bidirectional synchronization engine for iOS/Android field-operations and productivity apps where clients execute full CRUD offline for hours or days, then reconcile edits across multiple devices without silent data loss or corrupted partial state.

### Concrete SLOs & Scale Targets
- **Fleet Scale:** 2,000,000 monthly active devices; 150,000 concurrent online sessions; 12,000 sync batch requests/sec peak (morning shift reconnect storm).
- **Local UX Latency:** 100% of user writes commit locally to SQLite in <= 15 ms regardless of connectivity.
- **Sync Round-Trip Latency:** p95 <= 180 ms for delta push+pull batches of up to 100 mutations (<= 512 KB compressed).
- **Convergence Guarantee:** Strong eventual consistency — all devices observing the same mutation set converge to bit-identical state within <= 3 seconds of reconnect.
- **Durability:** Zero lost user mutations once acknowledged by local SQLite WAL; server-side mutation log retained for 90 days (snapshot fallback beyond 90 days).

## 2. System Architecture

```mermaid
flowchart LR
    UI["Mobile UI"] --> LocalDB[("Local SQLite WAL\nState + Outbox Queue")]
    LocalDB --> SyncAgent["Device Sync Agent\nBackoff + Batcher"]
    SyncAgent -->|"HTTPS POST /v1/sync/push\n+ GET /v1/sync/pull"| SyncAPI["Sync Gateway Service"]
    SyncAPI -->|"Serial Monotonic Seq"| ChangeLog[("PostgreSQL Change Log\n+ Entity Snapshots")]
    ChangeLog -->|"NOTIFY / Kafka"| PushNotifier["Wakeup Push Service\nAPNs / FCM / WebSocket"]
    PushNotifier -.->|"Silent Sync Hint"| SyncAgent
    SyncAPI --> BlobStore[("S3 Attachment Store\nPre-Signed URLs")]
```

## 3. Data Model & API Contract

### Local Outbox & Server Change Log Schema

```sql
-- Server monotonic log per workspace
CREATE TABLE sync_changelog (
    workspace_id    UUID NOT NULL,
    server_seq      BIGSERIAL NOT NULL,
    mutation_id     UUID NOT NULL,
    entity_type     TEXT NOT NULL,
    entity_id       UUID NOT NULL,
    field_patch     JSONB NOT NULL,
    hlc_timestamp   TEXT NOT NULL,     -- Hybrid Logical Clock: "<ms>-<counter>-<device_id>"
    tombstone       BOOLEAN NOT NULL DEFAULT FALSE,
    actor_id        UUID NOT NULL,
    PRIMARY KEY (workspace_id, server_seq),
    UNIQUE (workspace_id, mutation_id)
);
```

### API Contract

1. **Push Mutations (`POST /v1/sync/push`):**
   - Payload carries `workspace_id`, `device_id`, `schema_version`, and ordered array of up to 100 `mutations` (`mutation_id`, `entity_id`, `base_seq`, `hlc_timestamp`, `field_patch`).
   - Server deduplicates by `(workspace_id, mutation_id)`, applies field-level merge (LWW-Element-Map keyed by `hlc_timestamp` for scalar fields; OR-Set for tags; explicit conflict record for domain-critical state transitions), assigns monotonic `server_seq`, and returns `{acked_mutation_ids, conflicts, latest_server_seq}`.
2. **Pull Deltas (`GET /v1/sync/pull?workspace_id=...&since_seq=48210&limit=500`):**
   - Returns `{changes: [...], next_seq: 48710, has_more: true, min_retained_seq: 10000}`.
   - If `since_seq < min_retained_seq`, server returns `410 Gone` with a signed URL to download a compacted SQLite/NDJSON baseline snapshot.

## 4. Core Engineering Trade-Offs

| Decision | Chosen Approach | Rejected Alternative | Engineering Rationale |
| :--- | :--- | :--- | :--- |
| Conflict resolution model | Field-level LWW using Hybrid Logical Clocks (HLC) + explicit conflict queue for guarded transitions | Whole-row LWW using device wall clock | Whole-row LWW discards orthogonal concurrent edits (e.g., title edit vs. assignee edit); device wall clocks drift minutes/hours behind NTP, whereas HLC preserves causality. |
| Pull cursor mechanism | Server-assigned monotonic `server_seq` per workspace | Client timestamp polling (`updated_at > ?`) | Wall-clock timestamps miss concurrent in-flight transactions committed out of timestamp order; monotonic per-workspace sequence guarantees gap-free incremental pulls. |
| Attachment synchronization | Out-of-band resumable upload/download via pre-signed S3 URLs decoupled from metadata sync | Inline Base64 binaries inside sync JSON payloads | Keeps structured metadata sync sub-200 ms over poor 3G links and avoids bloating SQLite WAL and PostgreSQL change logs. |
| Tombstone retention | Soft-delete tombstones retained for 90 days; clients older than 90 days re-bootstrap from snapshot | Infinite tombstone retention | Bounds storage growth and query latency while preventing deleted entities from resurrecting on long-offline devices. |

## 5. Failure Modes & Mitigations

| Failure Mode | Detection Signal | Automated Mitigation | Recovery Procedure |
| :--- | :--- | :--- | :--- |
| Reconnect thundering herd after regional network outage | Sync API 5xx or queue depth > 5,000 | Clients apply decorrelated jittered exponential backoff (1 s to 120 s) + respect server `Retry-After` header | Autoscale stateless SyncAPI pods; prioritize push acks over low-priority background prefetch. |
| Partial batch commit / dropped response after server write | Client retries same `mutation_id` array | Server idempotently matches `UNIQUE(workspace_id, mutation_id)` and returns prior ack without duplicating `server_seq` | Client purges acked outbox entries strictly after durable local checkpoint update. |
| Local SQLite corruption or out-of-order schema migration | `PRAGMA integrity_check` failure on app launch | Quarantine corrupt DB file, preserve un-synced outbox JSON export if readable, re-bootstrap clean DB from server snapshot | Telemetry captures SQLite error code and OS version for crash analysis. |
| Malicious or severely skewed device clock (+5 years in future) | `abs(hlc_wall_ms - server_now_ms) > 300_000` | Server rejects mutation with `400 CLOCK_SKEW` and returns authoritative server time so client recalibrates HLC | Client adjusts HLC offset without altering OS clock and retries outbox. |

## 6. Security & Observability Invariants

- **Workspace Authorization on Every Entity:** Server verifies `(actor_id, workspace_id)` membership and entity ownership on both push and pull; a revoked user's pull immediately returns `403` and triggers local database wipe on the device.
- **At-Rest Device Encryption:** Local SQLite database encrypted via SQLCipher (AES-256-GCM) with key material stored in iOS Keychain / Android Keystore (`kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`).
- **Causality Invariant:** Every accepted push strictly satisfies `server_seq` monotonicity within a workspace, and client state after `pull` + local unacked outbox replay is deterministic across restarts.
- **Key Metrics & Alerts:** `sync_push_latency_ms` (alert p95 > 300 ms), `sync_conflict_rate` (alert > 2% of mutations), `sync_snapshot_rebootstrap_total`, `sync_clock_skew_rejections_total`.
