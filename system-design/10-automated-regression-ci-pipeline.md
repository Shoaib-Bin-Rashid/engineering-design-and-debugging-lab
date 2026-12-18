# 10. Automated Regression CI Pipeline

## 1. Problem Statement & Non-Functional Requirements

Design a deterministic, low-latency continuous integration and merge-queue platform for a 400-engineer polyglot monorepo (Python, TypeScript, Go, Rust) that prevents broken `main` commits, isolates flaky tests automatically, and guarantees hermetic reproducible builds.

### Concrete SLOs & Scale Targets
- **Throughput:** 3,000 PR pipeline runs/day; 250 merges/day to `main` (peak 60 merges/hour before release cut).
- **Pre-Merge Feedback Latency:** p50 <= 4 min, p95 <= 9 min for impacted unit + integration checks via dependency-graph test selection and remote build cache.
- **Main Branch Green Rate:** >= 99.5% of commits on `main` pass full test suite (enforced via speculative batch merge queue).
- **Flake Quarantine SLA:** Any test exhibiting > 2% non-deterministic failure rate across 50 runs on unchanged commits is automatically quarantined within 15 minutes with a tracked ticket.
- **Cache Hit Ratio:** >= 85% remote action/artifact cache hit rate on unchanged targets.

## 2. System Architecture

```mermaid
flowchart LR
    Dev["Developer PR"] --> Webhook["CI Orchestrator API"]
    Webhook --> Graph["Target Impact Graph\n(Bazel / Dependency DAG)"]
    Graph -->|"Affected Targets Only"| Scheduler["Ephemeral Runner Scheduler"]
    Scheduler --> Workers["Hermetic Build Workers\n(Linux/macOS Ephemeral VMs)"]
    Workers <-->|"Content-Addressed CAS"| RemoteCache[("Remote Action Cache\n(S3 + NVMe Front Tier)")]
    Workers -->|"JUnit / Coverage / Trace"| FlakeEngine["Flake Classifier & Quarantine DB"]
    Webhook -->|"Approved PR"| MergeQueue["Speculative Batch Merge Queue\n(Bisect on Batch Failure)"]
    MergeQueue -->|"Verified Fast-Forward"| MainRepo["Git main Branch"]
```

## 3. Data Model & API Contract

### Test Execution & Flake Telemetry Schema

```sql
CREATE TABLE test_runs (
    run_id          UUID PRIMARY KEY,
    commit_sha      CHAR(40) NOT NULL,
    target_id       TEXT NOT NULL,
    test_case_id    TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('PASS', 'FAIL', 'TIMEOUT', 'INFRA_ERROR')),
    duration_ms     INT NOT NULL,
    attempt_no      SMALLINT NOT NULL DEFAULT 1,
    action_digest   CHAR(64) NOT NULL,   -- SHA-256 of inputs + toolchain + env
    executed_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE quarantined_tests (
    test_case_id    TEXT PRIMARY KEY,
    owner_team      TEXT NOT NULL,
    flake_rate_pct  NUMERIC(5,2) NOT NULL,
    issue_url       TEXT NOT NULL,
    quarantined_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at      TIMESTAMPTZ NOT NULL  -- Auto-escalates if unfixed after 14 days
);
```

### Merge Queue Batch Contract (`POST /v1/merge-queue/enqueue`)

- Accepts `{pr_number, head_sha, priority: "NORMAL"|"HOTFIX"}`.
- Orchestrator groups up to `B = 5` compatible PRs into speculative merge commits `M1 = main+PR1`, `M2 = M1+PR2`, ..., `M5 = M4+PR5` and tests `M5` in parallel with `M1..M4` depending on queue depth.
- If `M5` passes, all 5 PRs fast-forward atomically. If `M5` fails, binary-search bisect isolates the exact offending PR in `O(log B)` builds and evicts only that PR without stalling healthy PRs.

## 4. Core Engineering Trade-Offs

| Decision | Chosen Approach | Rejected Alternative | Engineering Rationale |
| :--- | :--- | :--- | :--- |
| Merge verification strategy | Speculative batched merge queue with automatic binary bisect on failure | Testing only PR branch against stale `main` (GitHub default) or serial 1-by-1 queue | Stale-base PR testing lets semantic conflicts break `main`; serial 1-by-1 caps throughput at ~6 merges/hour for a 10-min suite. Speculative batching delivers >60 merges/hour with a green `main`. |
| Flaky test handling | Automatic 1x immediate retry on failure to detect `FAIL -> PASS` flakiness + automated quarantine into non-blocking lane with 14-day SLA | Blindly retrying 3 times and hiding flakes forever | Hiding flakes masks real concurrency/timing bugs and erodes signal; explicit quarantine keeps engineers unblocked while tracking flake debt to zero. |
| Build isolation | Hermetic content-addressed inputs (pinned toolchains, no internet during test step, clean ephemeral VM per job) | Persistent shared Jenkins runners with mutable `/tmp` and global pip/npm caches | Eliminates "works on CI cache / breaks on fresh checkout" pollution and prevents cross-PR supply-chain poisoning. |
| Remote cache trust boundary | Separate Read-Only cache tier for untrusted PRs vs. Read-Write trusted cache populated only by `main` / merge-queue jobs | Allowing any PR branch to write directly into shared production build cache | Prevents cache-poisoning attacks where an unmerged PR injects trojanized object artifacts into release builds. |

## 5. Failure Modes & Mitigations

| Failure Mode | Detection Signal | Automated Mitigation | Recovery Procedure |
| :--- | :--- | :--- | :--- |
| Cache poisoning or non-deterministic hash mismatch | Canary verification build (`--nocache`) output digest differs from cached digest | Invalidate poisoned action digest namespace immediately and rotate cache signing salt | Audit worker provenance logs; quarantine affected build rule until nondeterminism (timestamps/randomness) is fixed. |
| Runner fleet exhaustion during pre-release spike | Queue wait time p95 > 120 s | Autoscale spot + on-demand VM pools; deprioritize nightly fuzz/perf jobs behind merge-queue jobs | Enforce per-PR concurrency cancellation (auto-cancel superseded commits on same PR branch). |
| Poison pill PR stalls merge queue | Batch build fails and bisect isolates single PR | Automatically evict offending PR with linked failure log and re-batch remaining healthy PRs within 15 s | Developer fixes regression locally and re-enqueues. |
| Dependency graph under-selection misses subtle regression | Post-merge nightly full suite fails on target skipped by PR graph | Automatically revert offending commit or halt release train; tag missing dependency edge in graph validator | Add explicit BUILD/graph dependency declaration so future PRs trigger the affected target. |

## 6. Security & Observability Invariants

- **Zero-Secret Untrusted PR Execution:** PRs from forks or unapproved contributors run without deployment tokens, signing keys, or write access to the trusted remote cache.
- **SLSA Provenance Attestation:** Every release artifact built on `main` emits a signed in-toto / SLSA v1.0 provenance attestation binding exact Git commit SHA, pinned container digest, and test suite pass receipt.
- **Reproducibility Invariant:** Running the same `action_digest` twice in isolated workers must produce identical binary outputs (verified via 1% random shadow re-execution).
- **Key Metrics & Alerts:** `ci_pr_p95_duration_seconds` (alert > 600 s), `ci_main_green_ratio` (alert < 0.99), `ci_flake_quarantine_count`, `ci_remote_cache_hit_ratio` (alert < 0.80).
