# 08. High-Throughput Security Audit Log

## 1. Problem Statement & Non-Functional Requirements

Design a tamper-evident, append-only security audit logging system capable of ingesting authentication, authorization, secret-access, and admin mutation events across an entire cloud platform while proving cryptographic integrity for SOC 2 / ISO 27001 / forensics audits.

### Concrete SLOs & Scale Targets
- **Throughput:** 100,000 audit events/sec sustained; 400,000 events/sec burst (~400 MB/s raw JSON).
- **Ingest Acceptance Latency:** p95 <= 15 ms, p99 <= 40 ms for synchronous high-sensitivity events (`secret.read`, `role.grant`); async buffered SDK for standard events.
- **Query / Search Freshness:** Events searchable by `tenant_id`, `actor_id`, `action`, and `resource_id` within <= 10 seconds of ingestion.
- **Tamper Evidence:** Cryptographic Merkle/hash-chain sealing every 60 seconds (or 100,000 events) anchored to an independent WORM Object Lock store and external KMS-signed checkpoint.
- **Durability & Retention:** 99.999999999% object durability (S3 Object Lock Compliance Mode); 90 days hot indexed search; 7 years immutable cold retention.

## 2. System Architecture

```mermaid
flowchart LR
    Producers["Platform Services\n(Auth / Billing / Admin)"] -->|"mTLS Batch gRPC"| Collector["Audit Ingest Collector\n(Schema Validate + PII Scrub)"]
    Collector -->|"Ack after Quorum Append"| Kafka["Kafka Audit Log\nRF=3, min.insync.replicas=2"]
    Kafka --> Sealer["Merkle Sealer Worker\n(60s Segments + KMS Sign)"]
    Sealer --> WORM[("S3 Object Lock WORM\nParquet + Signed Manifests")]
    Sealer --> Anchor[("Append-Only Checkpoint Ledger\n(Separate AWS Account)")]
    Kafka --> Indexer["Search Indexer"]
    Indexer --> HotStore[("ClickHouse / OpenSearch\n90d Hot Query Tier")]
```

## 3. Data Model & API Contract

### Canonical Audit Event Envelope (JSON / Protobuf)

```json
{
  "event_id": "aud_01J9Z4K...",
  "schema_version": 2,
  "occurred_at": "2026-12-18T07:01:12.419Z",
  "received_at": "2026-12-18T07:01:12.431Z",
  "tenant_id": "tnt_8812",
  "actor": {"type": "USER", "id": "usr_441", "ip": "198.51.100.14", "session_id": "ses_91"},
  "action": "iam.api_key.create",
  "resource": {"type": "API_KEY", "id": "key_772"},
  "outcome": "SUCCESS",
  "request_id": "req_01J9Z4J...",
  "metadata": {"scopes": ["read:ledger"], "ttl_days": 30}
}
```

### Sealed Segment Manifest (Tamper-Evident Chain)

```json
{
  "segment_id": "seg_20261218_0701_p04",
  "partition": 4,
  "first_offset": 91820001,
  "last_offset": 91920000,
  "event_count": 100000,
  "merkle_root_sha256": "e3b0c442...",
  "prev_manifest_sha256": "9f86d081...",
  "kms_key_id": "arn:aws:kms:us-east-1:999999999999:key/audit-sign-v3",
  "signature_ecdsa_p256": "MEUCIQ..."
}
```

## 4. Core Engineering Trade-Offs

| Decision | Chosen Approach | Rejected Alternative | Engineering Rationale |
| :--- | :--- | :--- | :--- |
| Tamper-evidence granularity | Per-partition 60-second Merkle trees chained via `prev_manifest_sha256` and signed by an asymmetric KMS key in a separate security account | Synchronous per-event blockchain/hash-chain across all producers | Global serial hashing caps throughput at ~2k TPS; per-partition Merkle sealing scales horizontally to 400k+ EPS while still proving O(log N) inclusion and detecting any deleted, modified, or reordered event. |
| Hot query engine vs. WORM archive | Dual sink: ClickHouse for 90-day fast filtered queries + S3 Object Lock Compliance Mode Parquet for 7-year immutable truth | Storing all 7 years inside Elasticsearch/OpenSearch | OpenSearch cluster costs explode beyond 90 days and indices can be mutated by cluster admins; WORM Parquet cuts storage cost by ~15x and enforces hardware/cloud-level non-deletion. |
| Synchronous vs. async ingestion | Tiered producer policy: synchronous `Ack` for Tier-0 security mutations (IAM, KMS, RBAC); local disk-spilled async batching for high-volume read audits | Blocking every API read on audit pipeline availability | Prevents audit downstream brownouts from taking down non-sensitive reads while guaranteeing zero unlogged privilege escalations. |
| PII handling in immutable logs | Strict field allowlist + regex/token redactor before Kafka commit (never log bearer tokens, passwords, or raw PANs) | Log raw HTTP request bodies and redact on read | Because WORM storage cannot be edited post-seal, leaking a credential into an audit record forces immediate secret revocation and cannot be scrubbed from compliance buckets. |

## 5. Failure Modes & Mitigations

| Failure Mode | Detection Signal | Automated Mitigation | Recovery Procedure |
| :--- | :--- | :--- | :--- |
| Compromised production admin attempts to delete/alter logs | Unauthorized API call to WORM bucket or manifest chain verification failure | S3 Object Lock Compliance Mode blocks deletion even by root; checkpoint manifests live in a separate isolated Security AWS Account | Run automated verifier across date range, identify exact tampered hot-tier records, re-hydrate hot tier directly from verified WORM Parquet. |
| Kafka cluster degradation or partition leader election | Collector produce latency > 50 ms or `NotEnoughReplicas` | Tier-0 critical producers fail closed (`503`) to prevent unlogged IAM changes; Tier-1 producers buffer to encrypted local NVMe ring buffer (up to 4 GiB) | Drain local NVMe buffers once Kafka recovers; emit explicit `audit.buffer.overflow` sentinel event if ring buffer wraps. |
| Hot search indexer lag / ClickHouse outage | `audit_indexer_lag_seconds > 30` | WORM Sealer runs in an isolated Kafka consumer group so tamper-evident archiving continues uninterrupted | Scale ClickHouse ingest workers and replay from Kafka or S3 Parquet once healthy. |
| Schema drift / malformed producer event | Collector schema validation rejects event | Route invalid payload to signed quarantine topic with original raw hash + producer identity; never silently drop | Page owning service team; reject non-conforming schema deploys in CI via contract tests. |

## 6. Security & Observability Invariants

- **Cross-Account Trust Boundary:** Signing KMS keys and WORM destination buckets reside in a dedicated `sec-audit-vault` account with write-once IAM policies (`s3:PutObject` only, no `s3:DeleteObject` or `s3:PutObjectRetention` shortening).
- **Continuous Integrity Verification:** An independent hourly auditor job fetches the latest manifests from the vault account, recomputes Merkle roots over S3 Parquet segments, verifies ECDSA-P256 signatures and `prev_manifest_sha256` links, and alerts Sev-1 on any mismatch or missing offset range.
- **Monotonic Offset Coverage:** Every partition's `first_offset` in segment `N` must equal `last_offset + 1` of segment `N-1`, proving zero silent gaps between sealed batches.
- **Key Metrics & Alerts:** `audit_ingest_error_rate` (alert > 0.01%), `audit_chain_verify_failed_total` (alert > 0 immediately), `audit_seal_age_seconds` (alert > 120 s), `audit_pii_redaction_hits_total`.
