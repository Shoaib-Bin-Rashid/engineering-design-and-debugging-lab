# Engineering Design & Debugging Lab

A senior systems-engineering reference repository combining **12 concrete system design architecture specifications**, **15 executable Python root-cause debugging labs**, and a **14-topic differential-tested DSA interview oracle suite** (`60/60` pytest checks passing in `< 1s`).

- **Zero external runtime dependencies:** All 15 debugging labs run strictly on the Python 3.11+ standard library (`< 40 MB` RSS).
- **Empirically verified invariants:** Every debugging lab ships both a deterministic `*_buggy` reproducer (proven to fail its regression check in CI) and a minimal `*_fixed` implementation (proven to pass 100%).
- **Architecture specs without fluff:** Every design document specifies quantitative SLOs, Mermaid diagrams, concrete SQL/API contracts, trade-off matrices, failure-mode tables, and security/observability invariants.

---

## Repository Layout

```text
engineering-design-and-debugging-lab/
├── system-design/               # 12 production architecture specs with Mermaid, SLOs & failure tables
│   ├── 01-idempotent-payment-ledger.md
│   ├── 02-distributed-rate-limiter.md
│   ├── 03-offline-first-mobile-sync-engine.md
│   ├── 04-sandboxed-code-evaluation-runner.md
│   ├── 05-line-rate-dns-anomaly-triage.md
│   ├── 06-reliable-webhook-delivery-system.md
│   ├── 07-multi-tenant-rbac-authorization-service.md
│   ├── 08-high-throughput-security-audit-log.md
│   ├── 09-zero-downtime-schema-migration-orchestrator.md
│   ├── 10-automated-regression-ci-pipeline.md
│   ├── 11-vulnerability-finding-deduplication-pipeline.md
│   └── 12-ml-experiment-reproducibility-registry.md
├── src/debuglabs/
│   ├── labs.py                  # 15 paired buggy/fixed Python production bug labs (stdlib only)
│   └── dsa_oracle.py            # 14 canonical DSA algorithms paired with brute-force oracles
├── debugging/
│   └── POSTMORTEMS.md           # Symptom, root cause, signal, fix & invariant for all 15 labs
├── dsa-oracle/
│   └── SPOKEN_EXPLANATIONS_7POINT.md  # 7-point verbal reasoning guide across all 14 topics
├── tests/
│   ├── test_debug_labs.py       # 31 tests proving all 15 buggy fail & all 15 fixed pass
│   ├── test_design_docs.py      # 15 structural & quality-gate tests across all 12 specs + postmortems
│   └── test_dsa_oracle.py       # 14 randomized differential fuzz suites (optimal vs. brute-force oracle)
└── .github/workflows/ci.yml     # Python 3.11 & 3.13 CI matrix
```

---

## 12 System Design Architecture Specs

| # | Architecture Spec | Core Focus | Primary SLO / Invariant |
| :--- | :--- | :--- | :--- |
| 01 | [Idempotent Payment Ledger](system-design/01-idempotent-payment-ledger.md) | Double-entry ACID ledger, transactional outbox, sharded hot sinks | 2.5k–10k TPS, RPO=0, `SUM(debits) == SUM(credits)` |
| 02 | [Distributed Rate Limiter](system-design/02-distributed-rate-limiter.md) | Sliding-window Lua counters, local token leases, negative caching | 500k QPS global, p99 <= 8 ms, fail-open/closed tiers |
| 03 | [Offline-First Mobile Sync Engine](system-design/03-offline-first-mobile-sync-engine.md) | Local SQLite WAL, field-level HLC merge, monotonic `server_seq` | Local write <= 15 ms, strong eventual convergence <= 3 s |
| 04 | [Sandboxed Code Evaluation Runner](system-design/04-sandboxed-code-evaluation-runner.md) | Firecracker microVMs, pre-warmed snapshots, `vsock`, zero egress | p95 restore <= 300 ms, strict single-use VM disposal |
| 05 | [Line-Rate DNS Anomaly Triage](system-design/05-line-rate-dns-anomaly-triage.md) | `dnstap`/`AF_XDP`, Kafka partitioned by `eTLD+1`, HLL++ sketches | 250k–1M QPS, <0.01% drop, p95 alert <= 2 s |
| 06 | [Reliable Webhook Delivery System](system-design/06-reliable-webhook-delivery-system.md) | Slow-lane isolation, dual-sign HMAC rotation, SSRF egress proxy | 15k–60k/s dispatch, <= 5 ms noisy-neighbor impact |
| 07 | [Multi-Tenant RBAC Authorization Service](system-design/07-multi-tenant-rbac-authorization-service.md) | Centralized PDP, NATS version invalidation, PostgreSQL RLS | 120k–350k RPS, p99 <= 10 ms, revocation <= 2 s, fail-closed |
| 08 | [High-Throughput Security Audit Log](system-design/08-high-throughput-security-audit-log.md) | 60 s Merkle sealing, KMS signatures, cross-account WORM Object Lock | 100k–400k EPS, tamper-evident 7-year compliance |
| 09 | [Zero-Downtime Schema Migration Orchestrator](system-design/09-zero-downtime-schema-migration-orchestrator.md) | Expand-contract DDL, `lock_timeout=500ms`, AIMD keyset backfill | <= +5 ms OLTP p99 overhead, replica lag <= 250 ms |
| 10 | [Automated Regression CI Pipeline](system-design/10-automated-regression-ci-pipeline.md) | Impact DAG, hermetic CAS cache, speculative bisect merge queue | p95 PR feedback <= 9 min, `main` green >= 99.5% |
| 11 | [Vulnerability Finding Deduplication Pipeline](system-design/11-vulnerability-finding-deduplication-pipeline.md) | AST-anchored fingerprints, sightings graph, EPSS/KEV risk score | >= 98.5% dedup precision, <= 0.1% false-merge rate |
| 12 | [ML Experiment Reproducibility Registry](system-design/12-ml-experiment-reproducibility-registry.md) | Content-addressed dataset Merkle manifests, `safetensors` policy | 100k metrics/s, cryptographic promotion gate |

---

## 15 Executable Python Debugging Labs

Full incident analysis for each lab is documented in [`debugging/POSTMORTEMS.md`](debugging/POSTMORTEMS.md).

| # | Lab Identifier | Category | Bug Mechanism -> Verified Fix |
| :--- | :--- | :--- | :--- |
| 01 | `dbg_01_mutable_default_arg_leak` | State & Memory | Shared default `list` bleed -> `None` sentinel + fresh copy |
| 02 | `dbg_02_late_binding_closure_callbacks` | Closures & Scoping | Loop variable cell capture -> eager default argument binding |
| 03 | `dbg_03_float_accumulator_drift` | Numeric Precision | Binary float drift (`0.1+0.2`) -> `Decimal` to exact integer minor units |
| 04 | `dbg_04_utc_naive_vs_aware_comparison` | Time & Ordering | Naive vs. aware `TypeError`/offset skew -> UTC boundary normalization |
| 05 | `dbg_05_dict_mutation_during_iteration` | Collections | Live `del` during `.items()` -> snapshot expired keys first |
| 06 | `dbg_06_shallow_copy_nested_config` | State & Isolation | Shallow `.copy()` nested alias -> `copy.deepcopy()` isolation |
| 07 | `dbg_07_regex_catastrophic_backtracking` | Performance & Security | Exponential nested-quantifier ReDoS -> linear anchored regex |
| 08 | `dbg_08_unbounded_cache_memory_leak` | Resource Management | Unbounded `dict` growth -> `OrderedDict` bounded LRU eviction |
| 09 | `dbg_09_partial_write_non_atomic_file` | Durability & FS | Direct truncate/write corruption -> sibling temp + `fsync` + `os.replace` |
| 10 | `dbg_10_silent_exception_swallow_retry` | Error Handling | Bare `except Exception` swallow -> explicit transient-only retry tuple |
| 11 | `dbg_11_thread_race_counter_lost_updates` | Concurrency | Unsynchronized RMW lost updates -> `threading.Lock` critical section |
| 12 | `dbg_12_generator_exhaustion_reuse` | Streaming | Multi-pass generator exhaustion -> single-pass O(1) accumulator |
| 13 | `dbg_13_json_nan_infinity_serialization` | Serialization | Non-RFC-8259 `NaN`/`Infinity` -> `math.isfinite` + `allow_nan=False` |
| 14 | `dbg_14_case_folding_unicode_bypass` | Security & Validation | Naive `.lower()` bypass -> NFKC + `Cf`/`Cc` strip + `.casefold()` |
| 15 | `dbg_15_symlink_toctou_temp_path` | Security & FS | Predictable temp path symlink clobber -> `NamedTemporaryFile` (`O_EXCL`, `0o600`) |

---

## 14-Topic Differential-Tested DSA Interview Oracle

See [`dsa-oracle/SPOKEN_EXPLANATIONS_7POINT.md`](dsa-oracle/SPOKEN_EXPLANATIONS_7POINT.md) and [`src/debuglabs/dsa_oracle.py`](src/debuglabs/dsa_oracle.py). Covers all 14 core algorithmic domains (Arrays/Strings, Hash Maps, Two Pointers, Sliding Window, Binary Search, Monotonic Stack, Linked List, Trees, Graphs/Dijkstra, Dynamic Programming/LIS, Greedy Sweep-Line, Heap, Divide-and-Conquer Inversions, Bitmask Backtracking), with every optimal implementation fuzz-verified against an independent brute-force oracle.

---

## Quickstart & Verification

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest -v
```

Expected result: **60 passed, 0 failed** (31 lab verification tests proving all 15 `buggy` implementations fail and all 15 `fixed` implementations pass, 15 structural/integrity checks on the 12 design specs + postmortems, and 14 differential fuzz oracle suites).

---

## License

MIT — see [`LICENSE`](LICENSE).
