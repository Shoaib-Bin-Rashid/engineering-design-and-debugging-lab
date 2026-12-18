# 04. Sandboxed Code Evaluation Runner

## 1. Problem Statement & Non-Functional Requirements

Design a multi-tenant untrusted code execution platform (supporting coding benchmarks, automated grading, and AI agent tool execution) that runs arbitrary user-submitted Python, JS, Go, and C++ programs safely with deterministic resource limits and sub-second startup.

### Concrete SLOs & Scale Targets
- **Throughput:** 400 concurrent executions steady-state; 2,000 concurrent executions burst across a regional worker pool.
- **Cold-to-First-Instruction Startup:** p50 <= 120 ms, p95 <= 300 ms using pre-warmed microVM snapshots.
- **Execution Bounds (Default Policy):** CPU 2 vCPU max, wall timeout 15 s (configurable up to 60 s), RAM 512 MiB hard cap, ephemeral disk 256 MiB, stdout/stderr cap 1 MiB, max 64 PIDs.
- **Isolation Guarantee:** Zero container/VM escape to host kernel, zero cross-tenant filesystem/memory visibility, zero outbound internet egress by default.
- **Availability:** 99.95% job dispatch success; at-least-once job execution with idempotent result recording.

## 2. System Architecture

```mermaid
flowchart LR
    API["Submission API"] -->|"Validate + Enqueue"| Queue["Job Queue (SQS / NATS)"]
    Queue --> Scheduler["Pool Scheduler"]
    Scheduler -->|"Claim Pre-Warmed Slot"| Host["Bare-Metal Worker Host"]
    subgraph Host
        Agent["Host Runner Daemon"] -->|"vsock RPC"| VM["Firecracker MicroVM\nRead-Only Rootfs + Ephemeral Overlay"]
        SnapPool["Warm MicroVM Pool\n(Pre-booted Snapshots)"] -.->|"Restore <= 100ms"| VM
    end
    Agent -->|"Signed Result + Logs"| ResultStore[("PostgreSQL + S3 Artifacts")]
```

## 3. Data Model & API Contract

### Submission API Contract

- **Submit Job:** `POST /v1/evaluations`
```json
{
  "job_id": "eval_01J9X...",
  "runtime": "python3.12-std",
  "entrypoint": "pytest -q",
  "files": [
    {"path": "solution.py", "sha256": "...", "content_b64": "..."},
    {"path": "test_suite.py", "sha256": "...", "content_b64": "..."}
  ],
  "limits": {
    "wall_timeout_ms": 10000,
    "memory_mib": 256,
    "cpu_quota_ms": 5000,
    "network_policy": "none"
  }
}
```
- **Result Record Schema (`evaluations`):**
  - `job_id UUID PRIMARY KEY`
  - `status TEXT CHECK (status IN ('QUEUED','RUNNING','PASSED','FAILED','TIMED_OUT','OOM_KILLED','INFRA_ERROR'))`
  - `exit_code INT`, `wall_ms INT`, `peak_rss_kib INT`, `stdout_truncated BOOLEAN`, `stderr_truncated BOOLEAN`, `artifact_uri TEXT`

## 4. Core Engineering Trade-Offs

| Decision | Chosen Approach | Rejected Alternative | Engineering Rationale |
| :--- | :--- | :--- | :--- |
| Isolation boundary | Hardware-virtualized Firecracker microVMs (KVM) with dedicated guest kernel per job | Standard Docker containers (`runc`) sharing host Linux kernel | Untrusted code routinely probes kernel syscalls (`io_uring`, namespaces, eBPF). A dedicated guest kernel eliminates shared-kernel privilege escalation classes. |
| Startup performance | Pre-warmed snapshot restore + single-use VM disposal (never reuse VM across jobs) | Reusing warm containers across consecutive tenants | Snapshot restore achieves ~100 ms startup while guaranteeing zero residual memory, temp files, or background processes bleed between jobs. |
| Host-guest transport | Virtio `vsock` channel with strict length-prefixed framing | Guest networking / virtual bridge with IP tables | Removes the entire TCP/IP stack and network device from the guest when `network_policy == "none"`, eliminating SSRF and metadata-service (`169.254.169.254`) attacks. |
| Output capture | Streaming ring-buffer capped at 1 MiB on host daemon | Buffering unbounded stdout inside guest RAM or DB | Prevents print-loop DoS (`while True: print("A"*10000)`) from OOM-ing the host daemon or bloating Postgres rows. |

## 5. Failure Modes & Mitigations

| Failure Mode | Detection Signal | Automated Mitigation | Recovery Procedure |
| :--- | :--- | :--- | :--- |
| Fork bomb or infinite loop inside guest | Guest cgroup `pids.max=64` hit or host wall timer expires | Host runner sends `SIGKILL` to Firecracker VMM process, reclaims KVM slot, records `TIMED_OUT` | Destroy ephemeral block overlay immediately; increment tenant abuse telemetry. |
| Disk-fill attack inside `/tmp` | Ephemeral ext4 overlay hits 256 MiB quota (`ENOSPC`) | Guest writes fail cleanly with `ENOSPC`; host disk unaffected because overlay is fixed-size sparse image | Unlink image after VM termination; verify host pool free space > 20%. |
| Warm snapshot pool exhaustion during burst | `warm_pool_available < 10%` | Scheduler queues excess jobs with backpressure (`429` if queue > 30 s) and triggers bare-metal autoscaling | Cold-boot fallback microVMs (~450 ms) while autoscaler provisions additional KVM hosts. |
| Host crash mid-execution | Job visibility lease expires in queue (30 s heartbeat miss) | Queue redelivers job to healthy worker; idempotent status check prevents overwriting completed results | Mark interrupted attempt `INFRA_ERROR`, retry up to 2 times, quarantine unhealthy bare-metal node. |

## 6. Security & Observability Invariants

- **Strict Single-Use VM Invariant:** Every `job_id` maps 1:1 to a freshly restored microVM; VMM teardown and ephemeral disk shred are mandatory before the worker slot returns to the pool.
- **Defense-in-Depth on Host VMM:** Each Firecracker process runs inside `jailer` with chroot, dropped Linux capabilities, dedicated unprivileged UID/GID, and a strict seccomp-bpf allowlist.
- **Path Traversal Guard:** Host file materializer rejects any submitted file path containing `..`, leading `/`, symlink targets, or NUL bytes before mounting into the guest workspace.
- **Key Metrics & Alerts:** `sandbox_restore_latency_ms` (alert p95 > 350 ms), `sandbox_vm_teardown_failures_total` (alert > 0 immediately — potential leaked VMM), `sandbox_oom_ratio`, `sandbox_queue_wait_ms`.
