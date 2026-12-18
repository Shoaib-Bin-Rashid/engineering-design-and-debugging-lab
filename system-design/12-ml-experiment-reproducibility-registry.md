# 12. ML Experiment Reproducibility Registry

## 1. Problem Statement & Non-Functional Requirements

Design an ML experiment tracking, dataset lineage, and model artifact registry that guarantees any training run (classical ML or LLM fine-tuning) can be audited, compared, promoted to production, or bit-for-bit reproduced months later by linking immutable code commits, exact dataset snapshots, container digests, hyperparameters, and evaluation metrics.

### Concrete SLOs & Scale Targets
- **Throughput:** 5,000 concurrent training workers streaming metrics; 100,000 scalar metric points/sec sustained; 10,000 model/checkpoint artifacts registered per month (sizes 100 MB to 80 GB).
- **Metric Ingest Latency:** p95 <= 50 ms batch append (non-blocking SDK with local async buffer so training GPUs never stall waiting on registry I/O).
- **Artifact Upload / Download:** Saturates 10 Gbps per training node via multipart pre-signed S3/GCS direct transfer (control plane never proxies multi-GB weights).
- **Reproducibility Integrity:** 100% of promoted `PRODUCTION` models must have verified cryptographic digests for: Git SHA (clean tree), container image digest, dataset manifest SHA-256, random seeds, and evaluation report.
- **Availability & Durability:** 99.95% control-plane availability; 99.999999999% immutable artifact durability; zero orphaned production artifacts (GC protection).

## 2. System Architecture

```mermaid
flowchart LR
    Trainer["GPU Training Worker\n(Async Tracking SDK)"] -->|"HTTPS Metric Batches\n+ Lineage Metadata"| RegistryAPI["Experiment Registry API"]
    Trainer -->|"Direct Multipart Upload\n(Pre-Signed URL + SHA-256)"| ObjectStore[("Content-Addressed Object Store\n(Weights / Datasets / Logs)")]
    RegistryAPI --> MetaDB[("PostgreSQL Lineage Graph\nRuns + Datasets + Models")]
    RegistryAPI --> MetricTSDB[("ClickHouse / TimescaleDB\nHigh-Freq Loss & Eval Curves")]
    RegistryAPI -->|"Promote Gate Check"| Gate["Reproducibility & Eval Policy Gate"]
    Gate -->|"Signed Model Bundle"| Serving["Model Serving Registry\n(Staging / Production)"]
```

## 3. Data Model & API Contract

### Lineage & Model Registry Schema (PostgreSQL)

```sql
CREATE TABLE dataset_snapshots (
    dataset_digest  CHAR(64) PRIMARY KEY,   -- Merkle SHA-256 over sorted shard hashes
    name            TEXT NOT NULL,
    row_count       BIGINT NOT NULL,
    manifest_uri    TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE experiment_runs (
    run_id          UUID PRIMARY KEY,
    project_id      UUID NOT NULL,
    git_commit_sha  CHAR(40) NOT NULL,
    git_dirty       BOOLEAN NOT NULL,
    container_digest TEXT NOT NULL,         -- sha256:... immutable OCI digest
    dataset_digest  CHAR(64) NOT NULL REFERENCES dataset_snapshots(dataset_digest),
    hyperparams     JSONB NOT NULL,
    random_seeds    JSONB NOT NULL,         -- {"python": 42, "numpy": 42, "torch": 42}
    hardware_spec   JSONB NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('RUNNING','COMPLETED','FAILED','KILLED')),
    started_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at     TIMESTAMPTZ
);

CREATE TABLE model_versions (
    model_name      TEXT NOT NULL,
    version_num     INT NOT NULL,
    run_id          UUID NOT NULL REFERENCES experiment_runs(run_id),
    artifact_digest CHAR(64) NOT NULL,
    stage           TEXT NOT NULL CHECK (stage IN ('CANDIDATE','STAGING','PRODUCTION','ARCHIVED')),
    eval_metrics    JSONB NOT NULL,
    PRIMARY KEY (model_name, version_num)
);
```

### Artifact Registration & Promotion API

- **Create Run:** `POST /v1/runs` -> validates required lineage fields (`git_commit_sha`, `container_digest`, `dataset_digest`, `random_seeds`).
- **Finalize Artifact (`POST /v1/runs/{run_id}/artifacts/commit`):** Client supplies computed `sha256` and S3 ETag; server verifies object integrity and locks object immutable (versioned + legal hold if promoted).
- **Promote Model (`POST /v1/models/{name}/versions/{v}/promote`):**
  - Enforces hard gate before allowing `stage = 'PRODUCTION'`:
    1. `run.git_dirty == false` (no untracked local edits).
    2. `artifact_digest` verified against object store checksum.
    3. All required offline benchmark thresholds met on held-out golden dataset digest.

## 4. Core Engineering Trade-Offs

| Decision | Chosen Approach | Rejected Alternative | Engineering Rationale |
| :--- | :--- | :--- | :--- |
| Large checkpoint transfer path | Direct client-to-S3 multipart pre-signed URLs with server-verified SHA-256 manifest commit | Streaming 50 GB checkpoints through the Registry API server | Keeps API pods stateless and lightweight (< 512 MB RAM) while letting GPU nodes saturate full network bandwidth directly to object storage. |
| Dataset versioning | Content-addressed Merkle manifest of immutable Parquet/WebDataset shards (`dataset_digest`) | Mutable S3 prefix paths (`s3://bucket/train/latest/`) | Mutable paths silently corrupt reproducibility whenever upstream ETL overwrites a shard; content-addressed manifests guarantee exact historical dataset reconstruction without duplicating unchanged shards. |
| Metric storage separation | PostgreSQL for relational lineage graph + ClickHouse/TimescaleDB for high-frequency step metrics (`step, loss, grad_norm`) | Storing millions of step metrics in PostgreSQL JSONB or wide rows | Decouples high-volume time-series ingestion from ACID lineage/promotion queries, preventing metric bursts from locking model promotion transactions. |
| Serialization format for weights | Strict `safetensors` / ONNX weight bundles (no arbitrary code execution on load) | Python `pickle` / raw `.pt` `torch.load(..., weights_only=False)` | `pickle` deserialization executes arbitrary Python bytecode, turning a compromised artifact bucket into immediate RCE across inference clusters. |

## 5. Failure Modes & Mitigations

| Failure Mode | Detection Signal | Automated Mitigation | Recovery Procedure |
| :--- | :--- | :--- | :--- |
| Registry API outage during 48-hour GPU training run | SDK HTTP 5xx / timeout | SDK buffers metrics to local disk WAL (`~/.mlreg_spool/`) and resumes upload asynchronously without raising or blocking GPU training loop | Drain local spool on reconnect using idempotent `(run_id, metric_name, step)` upserts. |
| Dirty working tree or floating `:latest` container tag in production candidate | `git_dirty == true` or non-digest image tag (`:latest`) | Promotion gate hard-rejects `STAGING -> PRODUCTION` transition with `422 REPRODUCIBILITY_VIOLATION` | Re-run training from clean committed SHA and pinned `image@sha256:...` digest. |
| Accidental GC deletion of dataset shard still referenced by a `PRODUCTION` model | Garbage collector mark-and-sweep check | Reference-counted GC strictly pins every `dataset_digest` and `artifact_digest` reachable from any `STAGING`/`PRODUCTION` model + 90-day soft-delete tombstone | Restore from S3 versioning if bucket policy violated; audit GC dry-run logs. |
| Silent NaN/Inf metric emission corrupts comparison dashboards | SDK or API receives IEEE-754 `NaN`/`Infinity` | Reject non-finite values under RFC 8259 strict JSON (`allow_nan=False`), record explicit `metric_anomaly = 'NON_FINITE'` flag and step number | Alert training owner to gradient explosion without poisoning downstream SQL aggregations. |

## 6. Security & Observability Invariants

- **Zero-Pickle Deserialization Policy:** Promotion gate inspects uploaded model manifests and rejects `.pkl`/unsafe `.pt` artifacts unless explicitly signed in an isolated legacy waiver; default serving runtime accepts `safetensors` only.
- **Cryptographic Lineage Seal:** Every promoted `PRODUCTION` model receives an immutable signed lineage bundle (Cosign/KMS) chaining `model_digest -> run_id -> git_commit_sha + container_digest + dataset_digest`.
- **Idempotent Step Metrics:** Duplicate retries of `(run_id, metric_name, step)` are deduplicated via unique key so reconnects never double-plot or skew step curves.
- **Key Metrics & Alerts:** `mlreg_metric_ingest_p95_ms` (alert > 50 ms), `mlreg_promotion_gate_blocks_total`, `mlreg_orphaned_artifact_bytes`, `mlreg_checksum_verification_failures_total` (alert > 0 immediately).
